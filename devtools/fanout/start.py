"""Start one ready FR: branch, worktree, frozen goal, one session (directives 16, 21, 22, 29).

For FR-NNN fanout makes `work/fr-NNN-<slug>` at main's tip, in its own worktree beside the main checkout
(`<root>-worktrees/fr-NNN-<slug>`, one flat layout, directive 10). The worktree's first commit is
`goals/fr-NNN.toml`: one judge check per Acceptance line, run by the repo's frozen checker (`checker/goal_check.py`,
the one `land --auto` pins). Freezing is the digest: fanout records it, and the session's /goal names it, so a
loosened spec fails the check. The red-first `freeze` run spends judge calls, so it is the session's first act,
not fanout's. A repo without the checker on main starts nothing.

The session's launch command is one value, `$FANOUT_LAUNCH`, a command line with `{prompt}` (and optionally
`{fr}`, `{branch}`, `{worktree}`), run in the worktree, detached, its output in `<common>/fanout/fr-NNN.log`.
Default: local headless `claude -p`. Recorded choice (2026-12-08): `claude --cloud` exists (Claude Code 2.1.331)
but clones the current branch from GitHub, so the work branch would first need a gated push per FR, and its
start and return behaviour is not documented; until a cloud launch is verified, local is the default and cloud is
`FANOUT_LAUNCH='claude --cloud {prompt}'` after that push. The dispatch record (branch, worktree, command, pid,
digest) is `<common>/fanout/fr-NNN.json`. A start that fails part way removes its worktree and branch, so a
failed start never reads as in flight.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fanout.product import FR
from fanout.repo import Failed, Repo, git

CHECKER = "checker/goal_check.py"
DEFAULT_LAUNCH = "claude -p --permission-mode auto {prompt}"
DIGEST = re.compile(r"^[0-9a-f]{16}$")

# (argv, worktree, log) -> pid. Injected in tests so no session starts.
Launcher = Callable[[list[str], Path, Path], int]


def spawn(argv: list[str], cwd: Path, log: Path) -> int:
    with log.open("ab") as out:
        process = subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
    return process.pid


def launch_command(template: str, fr: FR, worktree: Path, prompt: str) -> list[str]:
    parts = shlex.split(template)
    if not any("{prompt}" in part for part in parts):
        raise Failed("FANOUT_LAUNCH must contain {prompt}")
    values = {"{prompt}": prompt, "{fr}": fr.id, "{branch}": fr.branch, "{worktree}": str(worktree)}
    out: list[str] = []
    for part in parts:
        for key, value in values.items():
            part = part.replace(key, value)
        out.append(part)
    return out


def toml_str(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def goal_spec(fr: FR, main: str) -> str:
    """One judge per Acceptance line, graded on the branch's whole diff against main."""
    evidence = f"git diff {main.removeprefix('refs/remotes/').removeprefix('refs/heads/')}...HEAD"
    lines = [
        "# Frozen by fanout from PRODUCT.md's Acceptance lines (directive 29). Do not edit: the digest covers it.",
        "[goal]",
        f"name = {toml_str(f'{fr.id}: {fr.title}')}",
        f"outcome = {toml_str(fr.outcome or fr.title)}",
        f'outcomes = ["{fr.id}"]',
    ]
    for i, line in enumerate(fr.acceptance, 1):
        lines += [
            "",
            "[[check]]",
            f'id = "acceptance-{i}"',
            'kind = "judge"',
            f'covers = ["{fr.id}"]',
            f"rubric = {toml_str(line)}",
            f"run = {toml_str(evidence)}",
        ]
    return "\n".join(lines) + "\n"


def brief(fr: FR, worktree: Path, spec: str, digest: str) -> str:
    n = len(fr.acceptance)
    acceptance = "\n".join(f"- {line}" for line in fr.acceptance)
    return f"""You are the one session for {fr.id}: {fr.title} (directive 29).
Branch {fr.branch}, worktree {worktree}. Work only here.

Outcome: {fr.outcome or fr.title}
Acceptance:
{acceptance}

You may edit only these paths (its Touches:): {", ".join(fr.touches or ())}.
A PreToolUse guard denies edit-tool writes elsewhere; do not route around it with shell writes.

Done means this frozen check passes; never edit {spec} or {CHECKER}:
/goal `python3 {CHECKER} check {spec} --expect {digest}` ends with `GOAL CHECK: PASS {n}/{n} digest={digest}`.
First run `python3 {CHECKER} freeze {spec}` to see it red.

When it passes: commit, push (the pre-push gate runs; never --no-verify), then land it yourself:
  land --record --outcome "<one sentence>" --goal {spec} --expect {digest} -- <the command that proves it>
  land --auto
Report the LANDED line. Do not start other FRs, queue work, or touch another worktree.
"""


@dataclass(frozen=True)
class Started:
    fr: FR
    worktree: Path
    pid: int
    digest: str


def start(repo: Repo, fr: FR, base: str, launcher: Launcher, template: str | None = None) -> Started:
    if subprocess.run(["git", "cat-file", "-e", f"{base}:{CHECKER}"], cwd=repo.root, check=False).returncode != 0:
        raise Failed(f"no {CHECKER} on main: a goal cannot be frozen")
    worktree = repo.root.parent / f"{repo.root.name}-worktrees" / fr.branch.removeprefix("work/")
    if worktree.exists():
        raise Failed(f"{worktree} already exists")
    records = repo.common / "fanout"
    records.mkdir(parents=True, exist_ok=True)
    git(["worktree", "add", "--quiet", "-b", fr.branch, str(worktree), base], repo.root)
    try:
        spec = f"goals/fr-{fr.number:03d}.toml"
        text = goal_spec(fr, repo.main)
        tomllib.loads(text)
        path = worktree / spec
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if path.read_text() != text:
            raise Failed(f"{spec} read back differently")
        git(["add", spec], worktree)
        git(["commit", "--quiet", "-m", f"fanout: freeze the {fr.id} goal from its Acceptance lines"], worktree)
        found = subprocess.run(
            [sys.executable, str(worktree / CHECKER), "digest", spec, "--root", str(worktree)],
            cwd=worktree,
            capture_output=True,
            text=True,
            check=False,
        )
        lines = found.stdout.strip().splitlines()
        digest = lines[-1] if lines else ""
        if found.returncode != 0 or not DIGEST.match(digest):
            raise Failed(f"{CHECKER} digest {spec}: {found.stdout.strip() or found.stderr.strip()}")
        prompt = brief(fr, worktree, spec, digest)
        argv = launch_command(template or os.environ.get("FANOUT_LAUNCH") or DEFAULT_LAUNCH, fr, worktree, prompt)
        log = records / f"fr-{fr.number:03d}.log"
        pid = launcher(argv, worktree, log)
    except BaseException:
        git(["worktree", "remove", "--force", str(worktree)], repo.root, check=False)
        git(["branch", "-D", fr.branch], repo.root, check=False)
        raise
    record = {
        "fr": fr.id,
        "branch": fr.branch,
        "worktree": str(worktree),
        "goal": spec,
        "digest": digest,
        "command": argv[: argv.index(prompt)] if prompt in argv else argv,
        "pid": pid,
        "log": str(log),
        "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (records / f"fr-{fr.number:03d}.json").write_text(json.dumps(record, indent=2) + "\n")
    return Started(fr, worktree, pid, digest)
