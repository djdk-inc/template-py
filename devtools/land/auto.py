"""land --auto: a workstream lands on main with no human step when all three of David's conditions hold.

David, 2026-12-06 (directive 25): "if the tests pass, the /goal is complete and the outcome is satisfied with data
to back it up then automerge (after the pre-push) returns clean. Clean up test artifacts, etc."

The three gates, each failing closed (directive 19):

1. gate record: the pre-push hook passed on the exact sha now on origin/<branch>. The hook writes
   `<git common dir>/land/gate/<sha>` after a green run on a clean HEAD equal to the pushed sha.
2. /goal check: the frozen checker, byte-identical to CHECKER_SHA256, prints
   `GOAL CHECK: PASS n/n digest=<the evidence's digest>` on the combined tree land is about to push.
3. evidence: a note on that sha in refs/notes/land, written by `land --record`, naming the outcome, the proof
   command and its output, and the sha it was taken on.

Landing itself is plain `land`: stack on origin/main, the repo's pre-push gate on the combined tree, then the
goal check there, then one atomic fast-forward. After a verified landing the workstream is cleaned up: its
worktree (never a dirty one), local branch, remote branch, test artifacts and land's scratch output. Dependency
caches (.venv, node_modules) and every other worktree stay.

The landing result is a note on the landed main commit in refs/notes/land, pushed to the remote, and the last
stdout line is `LANDED <sha>` (the in-flight board's result line, directive 24) or `NOT LANDED: <reasons>`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

from land import Abort, Lander, git, rev, say

# sha256 of checker/goal_check.py as frozen. A checker that differs is not the checker (directive 01).
# land/tests pin this to the file in this repo, so changing the checker means changing this line in the same PR.
CHECKER_SHA256 = "ec04dd54e1d0bc23d9b8fb3078d8e7b636d1dbe4cc1e494addf6d6a529dda9f0"
NOTES = "refs/notes/land"
NOTES_FETCHED = "refs/notes/land-remote"
OUTPUT_TAIL = 16_000  # characters of proof output kept in the record; the sha256 covers all of it
# Test output a workstream leaves behind. Removed on cleanup; anything else untracked makes a worktree dirty.
ARTIFACTS = (
    "test-results",
    "playwright-report",
    "blob-report",
    "coverage",
    "htmlcov",
    ".coverage",
    ".nyc_output",
    ".pytest_cache",
    "work/gate",
)


def sha256_file(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- notes -------------------------------------------------------------------


def read_note(cwd: Path, sha: str) -> dict[str, Any] | None:
    result = subprocess.run(
        ["git", "notes", f"--ref={NOTES}", "show", sha], cwd=cwd, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return cast(dict[str, Any], data) if isinstance(data, dict) else None


def write_note(cwd: Path, sha: str, record: dict[str, Any]) -> None:
    body = json.dumps(record, indent=2, sort_keys=True) + "\n"
    result = subprocess.run(
        ["git", "notes", f"--ref={NOTES}", "add", "-f", "-F", "-", sha],
        cwd=cwd,
        input=body,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise Abort(f"could not write the note on {sha[:10]}: {result.stderr.strip()}")


def fetch_notes(lander: Lander, cwd: Path) -> None:
    """Merge the remote's notes into ours; ours win a conflict (both sides key notes by sha)."""
    fetched = subprocess.run(
        ["git", "fetch", "--quiet", lander.remote, f"+{NOTES}:{NOTES_FETCHED}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if fetched.returncode != 0:
        return  # the remote has no notes yet
    if rev(NOTES, cwd) is None:
        git(["update-ref", NOTES, NOTES_FETCHED], cwd)
    else:
        git(["notes", f"--ref={NOTES}", "merge", "--quiet", "-s", "ours", NOTES_FETCHED], cwd)


def publish_notes(lander: Lander, cwd: Path) -> str:
    """Push refs/notes/land so the board and the frontend agent read the record from the remote."""
    error = ""
    for _ in range(3):
        fetch_notes(lander, cwd)
        # --no-verify: a notes ref carries no code; the pre-push gate has nothing to test in it.
        pushed = subprocess.run(
            ["git", "push", "--quiet", "--no-verify", lander.remote, f"{NOTES}:{NOTES}"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        if pushed.returncode == 0:
            return f"published to {lander.remote} {NOTES}"
        error = pushed.stderr.strip()
    return f"NOT published to {lander.remote} ({error}); it is in the local {NOTES}"


# --- land --record -------------------------------------------------------------


def record(
    lander: Lander,
    outcome: str | None,
    goal: str | None,
    expect: str | None,
    checker: str,
    data: list[str],
    command: list[str],
) -> int:
    """Run the proof command on a clean HEAD and write the evidence note on that sha."""
    root = lander.root
    missing = [name for name, value in (("--outcome", outcome), ("--goal", goal), ("--expect", expect)) if not value]
    if missing or not command:
        raise Abort(f"--record needs {', '.join(missing + ([] if command else ['-- COMMAND']))}")
    assert outcome and goal and expect
    if dirty := uncommitted(root):
        raise Abort(f"uncommitted changes, so evidence would not be of a commit: {', '.join(dirty)}")
    sha = git(["rev-parse", "HEAD"], root)
    checker_sha = sha256_file(root / checker)
    if checker_sha != CHECKER_SHA256:
        raise Abort(f"{checker} sha256 is {checker_sha}, not the frozen checker's {CHECKER_SHA256}")
    digest = subprocess.run(
        [sys.executable, str(root / checker), "digest", goal, "--root", str(root)],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if digest != expect:
        raise Abort(f"{goal} digest is {digest or 'unreadable'}, not {expect}: spec or frozen files changed")
    embedded: list[dict[str, str]] = []
    for name in data:
        path = root / name
        if not path.is_file():
            raise Abort(f"data file {name} does not exist")
        embedded.append({"path": name, "sha256": sha256_file(path) or "", "text": path.read_text(errors="replace")})
    say(f"proof: {' '.join(command)}")
    try:
        proof = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    except OSError as error:
        raise Abort(f"proof command could not start: {error}") from None
    output = proof.stdout + (("\n" + proof.stderr) if proof.stderr else "")
    if proof.returncode != 0:
        raise Abort(f"proof command exited {proof.returncode}, so it proves nothing:\n{output[-2000:]}")
    if git(["rev-parse", "HEAD"], root) != sha:
        raise Abort("HEAD moved while the proof ran")
    evidence: dict[str, Any] = {
        "kind": "evidence",
        "version": 1,
        "sha": sha,
        "branch": git(["branch", "--show-current"], root),
        "outcome": outcome,
        "goal": {"spec": goal, "digest": expect, "checker": checker, "checker_sha256": checker_sha},
        "proof": {
            "command": command,
            "exit": proof.returncode,
            "output": output[-OUTPUT_TAIL:],
            "output_sha256": hashlib.sha256(output.encode()).hexdigest(),
        },
        "data": embedded,
        "taken": now(),
    }
    write_note(root, sha, evidence)
    say(f"evidence recorded on {sha[:10]}; {publish_notes(lander, root)}")
    return 0


# --- land --auto ----------------------------------------------------------------


def evidence_problems(evidence: dict[str, Any] | None, tip: str) -> list[str]:
    if evidence is None:
        return [f"no evidence record on {tip[:10]} in {NOTES}: run land --record on that commit"]
    problems: list[str] = []
    goal = cast(dict[str, Any], evidence.get("goal")) if isinstance(evidence.get("goal"), dict) else {}
    proof = cast(dict[str, Any], evidence.get("proof")) if isinstance(evidence.get("proof"), dict) else {}
    if evidence.get("kind") != "evidence":
        problems.append(f"the note on {tip[:10]} is not an evidence record")
    if evidence.get("sha") != tip:
        problems.append(f"evidence was taken on {str(evidence.get('sha'))[:10]}, not the pushed {tip[:10]}")
    if not str(evidence.get("outcome") or "").strip():
        problems.append("evidence names no outcome")
    if proof.get("exit") != 0 or not proof.get("command") or "output" not in proof:
        problems.append("evidence has no passing proof command and output")
    if not goal.get("spec") or not goal.get("digest") or not goal.get("checker"):
        problems.append("evidence names no goal spec, digest and checker")
    if goal.get("checker_sha256") != CHECKER_SHA256:
        problems.append("evidence's checker sha256 is not the frozen checker's")
    return problems


def goal_check(lander: Lander, goal: dict[str, Any], head: str) -> tuple[str | None, str]:
    """Run the frozen checker on the combined tree (checked out at head). Returns (refusal, verdict line)."""
    tree = lander.tree
    checker = tree / str(goal["checker"])
    found = sha256_file(checker)
    if found != CHECKER_SHA256:
        return f"checker {goal['checker']} on {head[:10]} has sha256 {found}, not the frozen checker's", ""
    say(f"goal check on {head[:10]}: {goal['spec']} --expect {goal['digest']}")
    result = subprocess.run(
        [
            sys.executable,
            str(checker),
            "check",
            str(goal["spec"]),
            "--root",
            str(tree),
            "--expect",
            str(goal["digest"]),
        ],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = result.stdout.strip().splitlines()
    verdict = lines[-1] if lines else ""
    say(f"goal check: {verdict or 'no verdict line'}")
    passed = verdict.startswith("GOAL CHECK: PASS ") and verdict.endswith(f" digest={goal['digest']}")
    if result.returncode != 0 or not passed:
        return f"goal check is not a PASS on {lander.main} + branch: {verdict or result.stderr.strip()}", verdict
    return None, verdict


def run(lander: Lander, branch: str) -> int:
    git(["fetch", "--prune", "--quiet", lander.remote], lander.root)
    fetch_notes(lander, lander.root)
    problems: list[str] = []
    tip = rev(f"refs/remotes/{lander.remote}/{branch}", lander.root)
    if tip is None:
        return refuse(branch, [f"{branch} is not on {lander.remote}: push it (the pre-push gate runs) first"])
    try:
        lander.source(branch)  # refuses local commits that were never pushed
    except Abort as reason:
        problems.append(str(reason))
    if not (lander.home / "gate" / tip).is_file():
        problems.append(f"no pre-push gate record for {tip[:10]}: the gate never passed on the pushed sha")
    evidence = read_note(lander.root, tip)
    problems += evidence_problems(evidence, tip)
    if problems or evidence is None:
        return refuse(branch, problems)
    goal = cast(dict[str, Any], evidence["goal"])
    verdict: list[str] = []

    def verify(head: str) -> str | None:
        moved = rev(f"refs/remotes/{lander.remote}/{branch}", lander.root)
        if moved != tip:
            return f"{branch} moved to {str(moved)[:10]} after its evidence on {tip[:10]}"
        reason, line = goal_check(lander, goal, head)
        verdict.append(line)
        return reason

    lander.verify = verify
    lander.run([branch], dry_run=False)
    if lander.landed is None:
        return refuse(branch, [reason for _, reason in lander.ejected] or ["nothing landed"])
    base, head, _ = lander.landed
    actions = cleanup(lander, branch, tip, head)
    result: dict[str, Any] = {
        "kind": "landing",
        "version": 1,
        "landed": head,
        "main": lander.main,
        "base": base,
        "branch": branch,
        "source": tip,
        "gate": "green",
        "goal": verdict[-1] if verdict else "",
        "evidence": evidence,
        "cleanup": actions,
        "at": now(),
    }
    write_note(lander.tree, head, result)
    say(f"landing record on {head[:10]}; {publish_notes(lander, lander.tree)}")
    for action in actions:
        say(f"cleanup: {action}")
    print(f"LANDED {head}")
    return 0


def refuse(branch: str, problems: list[str]) -> int:
    for problem in problems:
        say(f"auto: refused {branch}: {problem}")
    print(f"NOT LANDED: {'; '.join(problems)}")
    return 1


# --- cleanup ----------------------------------------------------------------------


def worktrees(cwd: Path) -> list[tuple[Path, str]]:
    """(path, branch ref or '') for every worktree; the first is the main checkout."""
    found: list[tuple[Path, str]] = []
    for block in git(["worktree", "list", "--porcelain"], cwd).split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        if "worktree" in fields:
            found.append((Path(fields["worktree"]), fields.get("branch", "")))
    return found


def is_artifact(path: str) -> bool:
    return any(path == name or path.startswith(name + "/") for name in ARTIFACTS)


def uncommitted(path: Path) -> list[str]:
    """Paths changed or untracked in a worktree, test artifacts aside."""
    status = git(["status", "--porcelain", "--untracked-files=all"], path)
    return [line[3:] for line in status.splitlines() if not (line.startswith("?? ") and is_artifact(line[3:]))]


def clean_worktree(path: Path) -> str | None:
    """Remove test artifacts if they are all that is untracked. Returns why the worktree must stay, or None."""
    if other := uncommitted(path):
        return f"{len(other)} uncommitted path(s), e.g. {other[0]}"
    for name in ARTIFACTS:
        target = path / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
    return None


def inside(path: Path, here: Path) -> bool:
    return here == path or path in here.parents


def cleanup(lander: Lander, branch: str, tip: str, head: str, here: Path | None = None) -> list[str]:
    """After a verified landing: remove only what belongs to this workstream. Never a dirty worktree, never the one
    `here` stands in. A remote delete the server refuses (a git proxy's 403) is a warning, not a failure."""
    actions: list[str] = []
    cwd = lander.tree  # the workstream's own worktree may be about to go, and the process may be standing in it
    ref = f"refs/heads/{branch}"
    keep_branch = False
    listed = worktrees(cwd)
    for index, (path, held) in enumerate(listed):
        if held != ref:
            continue
        if index == 0:
            actions.append(f"kept {path}: it is the main checkout, so {branch} stays checked out there")
            keep_branch = True
            continue
        if here is not None and inside(path.resolve(), here.resolve()):
            actions.append(f"kept worktree {path} and branch {branch}: it is the current directory")
            keep_branch = True
            continue
        reason = clean_worktree(path)
        if reason:
            actions.append(f"kept dirty worktree {path} and branch {branch}: {reason}")
            keep_branch = True
            continue
        removed = subprocess.run(
            ["git", "worktree", "remove", str(path)], cwd=cwd, capture_output=True, text=True, check=False
        )
        if removed.returncode != 0:
            actions.append(f"kept worktree {path}: {removed.stderr.strip()}")
            keep_branch = True
        else:
            actions.append(f"removed worktree {path}")
    local = rev(ref, cwd)
    if local and not keep_branch:
        if local == tip:
            git(["branch", "-D", "--quiet", branch], cwd)
            actions.append(f"deleted local branch {branch}")
        else:
            actions.append(f"kept local branch {branch}: it is at {local[:10]}, not the landed {tip[:10]}")
    remote = git(["ls-remote", lander.remote, ref], cwd).split()
    if remote and remote[0] in (head, tip):
        deleted = subprocess.run(
            [
                "git",
                "push",
                "--quiet",
                "--no-verify",
                f"--force-with-lease={ref}:{remote[0]}",
                lander.remote,
                f":{ref}",
            ],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
        )
        if deleted.returncode == 0:
            actions.append(f"deleted {lander.remote}/{branch}")
        else:
            actions.append(f"warning: kept {lander.remote}/{branch}, delete refused: {deleted.stderr.strip()}")
    elif remote:
        actions.append(f"kept {lander.remote}/{branch}: it moved to {remote[0][:10]} after landing")
    for sha in {tip, head}:
        (lander.home / "gate" / sha).unlink(missing_ok=True)
    (lander.home / "pre-push.stdin").unlink(missing_ok=True)
    lander.scrub()
    actions.append("cleared land's scratch tree output (kept .venv, node_modules)")
    return actions
