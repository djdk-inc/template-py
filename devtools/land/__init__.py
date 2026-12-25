"""land: move main forward only to a tree that passed the repo's own pre-push gate on top of current main.

Directive 25. One landing per clone at a time (a lock in the git common dir). Each attempt:

1. fetch, and start a scratch worktree at origin/main;
2. cherry-pick each branch in order; a branch that conflicts is ejected and the rest go on;
3. fix any flagged package on the combined tree and commit it (remedy, FR-32), then run the repo's pre-push hook (`git hook run pre-push`, main's ref on stdin) on the combined tree, unless the
   pre-push gate already passed on that exact commit: every branch fast-forwarded (no cherry-pick, no land-stacked
   or allocation commit) and the hook's record `<git common dir>/land/gate/<sha>` exists for the batch head;
   red with several branches bisects the batch prefixes, ejects the first red branch, and retries the rest;
4. push the rebased PR branches (atomic, lease-protected), then main; main only fast-forwards, so if origin
   moved that push is refused and the attempt repeats on the new main.

A branch already on top of main fast-forwards and keeps its commits. A rebased branch is moved to its landed
commit before main moves, so main takes in each PR's head and GitHub marks the PR merged (one push moving both
reads as a PR with no diff, and GitHub closes it unmerged).
Branches are taken from origin (the pushed, pre-push-gated state); a never-pushed branch is refused.
A repo may add an executable `land-stacked` hook beside its pre-push hook: it runs in the scratch tree right after
each branch is stacked (argument: the branch), may commit there (in-flight allocates FR numbers this way, so two
landings never claim the same number), and a failing hook ejects that branch. Its commits are gated and land with it.

After a landing, each landed branch is deleted locally and on the remote (a refused remote delete is a warning), and its
worktree is removed if clean and not the current directory. `--keep` skips this.

`land --auto` lands one workstream with no human step when its gate record, /goal check and evidence all hold,
then cleans up after it (land/auto.py). `land --record` writes the evidence record.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import frgroup
import remedy
from toolversion import banner

PUSH_ATTEMPTS = 5
PRODUCT = "PRODUCT.md"
# A PRODUCT.md row starts (after markdown list, table, heading or quote marks) with its FR id (directive 16).
FR_ROW = re.compile(r"^([ \t#>*|+-]*)FR-(\d+|N+)\b", re.MULTILINE)


def allocate_frs(text: str, used: int = 0) -> tuple[str, list[str]]:
    numbers = [m.group(2) for m in FR_ROW.finditer(text) if m.group(2).isdigit()]
    width = max((len(n) for n in numbers if n.startswith("0")), default=0)
    following = max([used, *(int(n) for n in numbers)])
    labels: list[str] = []

    def number(match: re.Match[str]) -> str:
        nonlocal following
        if match.group(2).isdigit():
            return match.group(0)
        following += 1
        labels.append(f"FR-{following:0{width}d}")
        return f"{match.group(1)}{labels[-1]}"

    return FR_ROW.sub(number, text), labels


class Abort(Exception):
    pass


@dataclass
class Tip:
    branch: str
    sha: str
    commits: int
    fast_forward: bool = False


def git(args: list[str], cwd: Path, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise Abort(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def rev(ref: str, cwd: Path) -> str | None:
    out = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return out.stdout.strip() if out.returncode == 0 else None


def say(line: str) -> None:
    sys.stdout.write(f"land: {line}\n")
    sys.stdout.flush()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Lander:
    def __init__(self, cwd: Path, remote: str, main: str | None) -> None:
        self.root = Path(git(["rev-parse", "--show-toplevel"], cwd)).resolve()
        common = Path(git(["rev-parse", "--git-common-dir"], self.root))
        self.common = (common if common.is_absolute() else self.root / common).resolve()
        self.remote = remote
        if remote not in git(["remote"], self.root).splitlines():
            raise Abort(f"no remote named {remote}")
        self.url = git(["remote", "get-url", remote], self.root)
        self.main = main or self._default_branch()
        self.hooks_path = git(["config", "--get", "core.hooksPath"], self.root, check=False) or None
        self.home = self.common / "land"
        self.tree = self.home / "tree"
        self.lock = self.home / "lock"
        # Called with the gated head before the push; a returned reason refuses the push (land --auto).
        self.verify: Callable[[str], str | None] | None = None
        self.ejected: list[tuple[str, str]] = []
        self.landed: tuple[str, str, list[Tip]] | None = None  # (base, head, tips) once main moved
        self.sources: dict[str, str] = {}  # branch -> the pushed sha it was taken from

    def _default_branch(self) -> str:
        head = git(["symbolic-ref", "--quiet", f"refs/remotes/{self.remote}/HEAD"], self.root, check=False)
        return head.rsplit("/", 1)[-1] if head else "main"

    # lock -----------------------------------------------------------------
    def acquire(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        try:
            self.lock.mkdir()
        except FileExistsError:
            owner = self.lock / "pid"
            try:
                pid = int(owner.read_text())
            except (OSError, ValueError):
                pid = -1
            if pid > 0 and alive(pid):
                raise Abort(f"another landing (pid {pid}) holds {self.lock}") from None
            shutil.rmtree(self.lock, ignore_errors=True)
            self.lock.mkdir()
        (self.lock / "pid").write_text(str(os.getpid()))

    def release(self) -> None:
        shutil.rmtree(self.lock, ignore_errors=True)

    # scratch tree -----------------------------------------------------------
    def prepare_tree(self, sha: str) -> None:
        listed = git(["worktree", "list", "--porcelain"], self.root)
        paths = {Path(line[9:]).resolve() for line in listed.splitlines() if line.startswith("worktree ")}
        if self.tree.resolve() not in paths:
            if self.tree.exists():
                shutil.rmtree(self.tree)
            git(["worktree", "prune"], self.root)
            git(["worktree", "add", "--detach", str(self.tree), sha], self.root)
        self.checkout(sha)

    def checkout(self, sha: str) -> None:
        git(["cherry-pick", "--abort"], self.tree, check=False)
        git(["checkout", "--detach", "--force", sha], self.tree)
        git(["reset", "--hard", "--quiet", sha], self.tree)
        # Dependencies survive between landings; everything else the gate sees is the tree under test.
        self.scrub()

    def scrub(self) -> None:
        git(["clean", "-fdxq", "-e", ".venv", "-e", "node_modules", "-e", ".build"], self.tree)

    # branches ---------------------------------------------------------------
    def source(self, branch: str) -> str:
        remote_sha = rev(f"refs/remotes/{self.remote}/{branch}", self.root)
        local_sha = rev(f"refs/heads/{branch}", self.root)
        if local_sha and not remote_sha:
            raise Abort(f"was never pushed to {self.remote}; push it (pre-push runs) first")
        if remote_sha and local_sha and local_sha != remote_sha:
            ahead = git(["rev-list", "--count", f"{remote_sha}..{local_sha}"], self.root)
            if ahead != "0":
                raise Abort(f"has {ahead} commit(s) not pushed to {self.remote}; push it (pre-push runs) first")
        sha = remote_sha or local_sha
        if sha is None:
            raise Abort("no such branch locally or on the remote")
        self.sources[branch] = sha
        return sha

    def _is_ancestor(self, older: str, newer: str) -> bool:
        check = subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=self.tree, check=False)
        return check.returncode == 0

    def stack(self, base: str, branches: list[str]) -> tuple[list[Tip], list[tuple[str, str]]]:
        tips: list[Tip] = []
        ejected: list[tuple[str, str]] = []
        for branch in branches:
            head = git(["rev-parse", "HEAD"], self.tree)
            try:
                src = self.source(branch)
            except Abort as reason:
                ejected.append((branch, str(reason)))
                continue
            if reason := self.one_group(branch, src):
                ejected.append((branch, reason))
                continue
            if self._is_ancestor(head, src):
                # Already on top of the stack: fast-forward, keeping the branch's own commits (and its PR's head).
                git(["checkout", "--detach", "--quiet", src], self.tree)
                if reason := self.stacked(branch, head):
                    ejected.append((branch, reason))
                    continue
                count = int(git(["rev-list", "--count", f"{head}..HEAD"], self.tree))
                tip = git(["rev-parse", "HEAD"], self.tree)
                tips.append(Tip(branch, tip, count, fast_forward=tip == src))
                continue
            commits = git(
                ["rev-list", "--reverse", "--no-merges", "--cherry-pick", "--right-only", f"HEAD...{src}"], self.tree
            ).split()
            if commits:
                pick = subprocess.run(
                    ["git", "cherry-pick", "--empty=drop", *commits],
                    cwd=self.tree,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if pick.returncode != 0:
                    files = git(["diff", "--name-only", "--diff-filter=U"], self.tree, check=False).replace("\n", ", ")
                    self.checkout(head)
                    remedy = (
                        f"force push is denied, so rebase it onto {self.remote}/{self.main} under a new branch "
                        "name, push that (pre-push runs), land it, and close the old PR as superseded"
                    )
                    ejected.append(
                        (branch, f"conflicts with {self.main} + batch in {files or 'its commits'}; {remedy}")
                    )
                    continue
            if reason := self.stacked(branch, head):
                ejected.append((branch, reason))
                continue
            count = int(git(["rev-list", "--count", f"{head}..HEAD"], self.tree))
            tips.append(Tip(branch, git(["rev-parse", "HEAD"], self.tree), count))
        if tips:
            say(f"stacked {', '.join(t.branch for t in tips)} on {self.main} {base[:10]}")
        return tips, ejected

    def one_group(self, branch: str, src: str) -> str | None:
        # Scope is soft (owner, 2026-12-22): in a repo whose main opts in with a [tool.frgroup] table, land names a
        # branch that builds more than one FR group and lands it anyway.
        try:
            verdict = frgroup.check(
                self.root, src, branch, f"refs/remotes/{self.remote}/{self.main}", require_config=True
            )
        except frgroup.Refused as error:
            say(f"frgroup {branch}: {error} (scope is soft, landing anyway)")
            return None
        if verdict.ok:
            return None
        for line in verdict.lines:
            say(f"frgroup {branch}: {line.strip()} (scope is soft, landing anyway)")
        return None

    def stacked(self, branch: str, head: str) -> str | None:
        hook = self.hook_file().with_name("land-stacked")
        if not (hook.is_file() and os.access(hook, os.X_OK)):
            return None
        result = subprocess.run([str(hook), branch], cwd=self.tree, capture_output=True, text=True, check=False)
        for line in (result.stdout + result.stderr).splitlines():
            say(f"land-stacked {branch}: {line}")
        if result.returncode == 0 and not git(["status", "--porcelain"], self.tree):
            return None
        self.checkout(head)
        if result.returncode != 0:
            return f"its land-stacked hook failed (exit {result.returncode})"
        return "its land-stacked hook left uncommitted changes"

    def used_frs(self, head: str) -> int:
        # A number once used stays retired (directive 16): the highest FR row ever in PRODUCT.md's history counts.
        history = git(["log", "-p", "--format=", head, "--", PRODUCT], self.tree, check=False)
        rows = re.finditer(r"^[+-][ \t#>*|+-]*FR-(\d+)\b", history, re.MULTILINE)
        used = [int(m.group(1)) for m in rows]
        # A PRODUCT/FR-<n>/ directory (or any FR-<n> path) in the branch or in main's tree also retires its number,
        # even when PRODUCT.md never listed it.
        for ref in (head, f"refs/remotes/{self.remote}/{self.main}"):
            names = git(["ls-tree", "-r", "-t", "--name-only", ref, "--", "PRODUCT"], self.tree, check=False)
            used += [int(n) for n in re.findall(r"(?:^|/)FR-(\d+)(?=/|$)", names, re.MULTILINE)]
            product = git(["show", f"{ref}:{PRODUCT}"], self.tree, check=False)
            used += [int(m.group(2)) for m in FR_ROW.finditer(product) if m.group(2).isdigit()]
        return max(used, default=0)

    def allocate(self, head: str) -> str:
        # Register numbers are allocated here, never claimed on a branch (directive 16): FR-NNN rows get the next free
        # numbers in one commit on top of the batch, and that commit is what the gate tests and main takes.
        self.checkout(head)
        path = self.tree / PRODUCT
        if not path.is_file():
            return head
        text, labels = allocate_frs(path.read_text(), self.used_frs(head))
        if not labels:
            return head
        path.write_text(text)
        if path.read_text() != text:
            raise Abort(f"{PRODUCT} read back differently after allocating {', '.join(labels)}")
        git(["add", PRODUCT], self.tree)
        git(["commit", "--quiet", "-m", f"land: allocate {', '.join(labels)} in {PRODUCT}"], self.tree)
        say(f"allocated {', '.join(labels)} in {PRODUCT}")
        return git(["rev-parse", "HEAD"], self.tree)

    # advisories -------------------------------------------------------------
    def mend(self, head: str) -> str:
        # An advisory is fixed here, on the tree about to be gated, so main takes the fix with the landing (FR-32).
        self.checkout(head)
        outcome = remedy.fix(self.tree)
        for line in remedy.lines(outcome):
            say(f"remedy: {line}")
        try:
            fixed = remedy.commit(self.tree)
        except remedy.Broken as error:
            raise Abort(str(error)) from None
        if outcome.problems:
            if outcome.removed and fixed:
                branch = f"{ESCALATION}-{fixed[:10]}"
                git(["push", "--no-verify", self.remote, f"{fixed}:refs/heads/{branch}"], self.tree)
                say(f"the removal and its escalation are on {self.remote}/{branch}")
            raise Abort("a flagged package is not resolved (above); nothing lands until it is")
        return fixed or head

    def prepared(self, sha: str) -> str:
        return self.mend(self.allocate(sha))

    # gate -------------------------------------------------------------------
    def hook_file(self) -> Path:
        if self.hooks_path is None:
            return self.common / "hooks" / "pre-push"
        path = Path(self.hooks_path).expanduser()
        return (path if path.is_absolute() else self.tree / path) / "pre-push"

    def gate(self, sha: str, base: str) -> bool:
        self.checkout(sha)
        hook = self.hook_file()
        if not (hook.is_file() and os.access(hook, os.X_OK)):
            raise Abort(f"no executable pre-push hook at {hook}: there is no gate, so nothing lands")
        stdin = self.home / "pre-push.stdin"
        ref = f"refs/heads/{self.main}"
        stdin.write_text(f"{ref} {sha} {ref} {base}\n")
        config = ["-c", f"core.hooksPath={self.hooks_path}"] if self.hooks_path else []
        say(f"gate on {sha[:10]} (base {base[:10]})")
        started = time.monotonic()
        args = [self.remote, self.url, *(["--force"] if "lefthook" in hook.read_text(errors="replace") else [])]
        result = subprocess.run(
            ["git", *config, "hook", "run", f"--to-stdin={stdin}", "pre-push", "--", *args],
            cwd=self.tree,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        print(result.stdout, end="")
        green = result.returncode == 0
        if green and NOTHING_RAN.search(result.stdout):
            say("gate ran nothing (lefthook skipped every job): a gate that does no work is not a pass")
            green = False
        say(f"gate {'green' if green else 'RED'} in {time.monotonic() - started:.1f}s")
        if not green:
            self.keep_red_logs(sha)
        return green

    def keep_red_logs(self, sha: str) -> None:
        logs = self.tree / "work" / "gate"
        if not logs.is_dir():
            return
        kept = self.home / "red" / sha[:12]
        shutil.rmtree(kept, ignore_errors=True)
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(logs, kept)
        say(f"red gate logs kept in {kept}")

    def pushed_green(self, head: str, tips: list[Tip]) -> bool:
        # The head is the exact sha on origin/<branch> (every tip fast-forwarded, nothing added on top), so a record
        # written by the pre-push hook at push is this commit's own gate result: running the hook again proves nothing.
        if head != tips[-1].sha or not all(tip.fast_forward for tip in tips):
            return False
        record = self.home / "gate" / head
        if not record.is_file():
            return False
        say(f"gate already green on {head[:10]} at push ({record.read_text().strip()}); not run again")
        return True

    def first_red(self, tips: list[Tip], base: str) -> int:
        # The batch tip is red and base (main) is taken as green: find the shortest red prefix.
        lo, hi = 0, len(tips) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if self.gate(self.prepared(tips[mid].sha), base):
                lo = mid + 1
            else:
                hi = mid
        return lo

    # push -------------------------------------------------------------------
    def push(self, head: str, tips: list[Tip]) -> bool:
        # Rebased PR branches move first, then main. GitHub marks a PR merged when main takes in its head commit;
        # moving the head and main in one push reads as a PR with no diff, and GitHub closes it unmerged.
        leases: list[str] = []
        refspecs: list[str] = []
        for tip in tips:
            current = rev(f"refs/remotes/{self.remote}/{tip.branch}", self.root)
            if current and tip.commits and current != tip.sha:
                leases.append(f"--force-with-lease=refs/heads/{tip.branch}:{current}")
                refspecs.append(f"{tip.sha}:refs/heads/{tip.branch}")
        # --no-verify: this exact commit just passed this exact hook in gate(); running it again proves nothing.
        push = ["git", "push", "--porcelain", "--no-verify"]
        steps: list[list[str]] = []
        if refspecs:
            steps.append([*push, "--atomic", *leases, self.remote, *refspecs])
        steps.append([*push, self.remote, f"{head}:refs/heads/{self.main}"])
        for args in steps:
            result = subprocess.run(args, cwd=self.tree, capture_output=True, text=True, check=False)
            if result.returncode != 0:
                say(f"push refused ({self.remote} moved?): {result.stdout.strip() or result.stderr.strip()}")
                return False
        remote_head = git(["ls-remote", self.remote, f"refs/heads/{self.main}"], self.tree).split()
        if not remote_head or remote_head[0] != head:
            raise Abort(f"push reported success but {self.remote}/{self.main} is {remote_head[:1]}, not {head}")
        return True

    def publish_gate_note(self, head: str, base: str) -> None:
        tracking = f"refs/remotes/{self.remote}/{GATE_BRANCH}"
        fetched = subprocess.run(
            ["git", "fetch", "--quiet", self.remote, f"+refs/heads/{GATE_BRANCH}:{tracking}"],
            cwd=self.tree,
            capture_output=True,
            check=False,
        )
        parent = ["-p", tracking] if fetched.returncode == 0 else []
        made = subprocess.run(
            ["git", "commit-tree", EMPTY_TREE, *parent, "-m", f"land gate green: {head} on {base}"],
            cwd=self.tree,
            capture_output=True,
            text=True,
            check=False,
        )
        pushed = made.returncode == 0 and subprocess.run(
            ["git", "push", "--no-verify", "--quiet", self.remote, f"{made.stdout.strip()}:refs/heads/{GATE_BRANCH}"],
            cwd=self.tree,
            capture_output=True,
            text=True,
            check=False,
        )
        if not pushed or pushed.returncode != 0:
            detail = made.stderr if made.returncode != 0 else getattr(pushed, "stderr", "")
            say(f"gate record not published (the landing stands): {detail.strip()}")

    # run --------------------------------------------------------------------
    def run(self, branches: list[str], dry_run: bool) -> int:
        if self.main in branches:
            raise Abort(f"{self.main} is the target, not a branch to land")
        active = list(branches)
        ejected: list[tuple[str, str]] = []
        pushes = 0
        while active:
            git(["fetch", "--prune", "--quiet", self.remote], self.root)
            base = rev(f"refs/remotes/{self.remote}/{self.main}", self.root)
            if base is None:
                raise Abort(f"{self.remote}/{self.main} does not exist")
            self.prepare_tree(base)
            tips, out = self.stack(base, active)
            ejected += out
            active = [tip.branch for tip in tips]
            if not tips:
                break
            head = self.prepared(tips[-1].sha)
            if not self.pushed_green(head, tips):
                green = self.gate(head, base)
            else:
                green = True
            if not green:
                bad = 0 if len(tips) == 1 else self.first_red(tips, base)
                ejected.append((tips[bad].branch, f"gate red on {self.main} + batch through this branch"))
                active.remove(tips[bad].branch)
                continue
            if self.verify is not None and (reason := self.verify(head)):
                ejected += [(tip.branch, reason) for tip in tips]
                return self.report([], ejected, landed=False)
            if dry_run:
                say(f"dry run: would move {self.main} {base[:10]} -> {head[:10]}")
                return self.report(tips, ejected, landed=False)
            if self.push(head, tips):
                say(f"{self.main} {base[:10]} -> {head[:10]}, verified by read-back")
                self.publish_gate_note(head, base)
                self.landed = (base, head, tips)
                return self.report(tips, ejected, landed=True)
            pushes += 1
            if pushes >= PUSH_ATTEMPTS:
                raise Abort(f"{self.remote}/{self.main} kept moving; gave up after {pushes} attempts")
        return self.report([], ejected, landed=False)

    def report(self, tips: list[Tip], ejected: list[tuple[str, str]], landed: bool) -> int:
        self.ejected = ejected
        for tip in tips:
            say(f"{'landed' if landed else 'ready'} {tip.branch} as {tip.sha[:10]} ({tip.commits} commits)")
        for branch, reason in ejected:
            say(f"ejected {branch}: {reason}")
        if not tips:
            return 1
        return 2 if ejected else 0


# Directive 29: every landing starts the FRs it made ready. Its report goes to stderr (land --auto's last stdout
# line stays LANDED <sha>), and a fanout failure is reported, never undoes the landing.
GATE_BRANCH = "land-gate"
ESCALATION = "security-escalation"
NOTHING_RAN = re.compile(r"no matching push files", re.IGNORECASE)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
FANOUT = [sys.executable, "-m", "fanout"]
FANOUT_TIMEOUT = 600


def fan_out(lander: Lander) -> None:
    cwd = lander.root if lander.root.is_dir() else lander.common.parent
    try:
        result = subprocess.run(
            [*FANOUT, "--remote", lander.remote, "hook", "land"],
            cwd=cwd,
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join(
                    [str(Path(__file__).resolve().parent.parent), *filter(None, [os.environ.get("PYTHONPATH")])]
                ),
            },
            capture_output=True,
            text=True,
            timeout=FANOUT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        sys.stderr.write(f"land: fanout failed (the landing stands): {error}\n")
        return
    for line in (result.stdout + result.stderr).splitlines():
        sys.stderr.write(f"land: {line}\n")
    if result.returncode != 0:
        sys.stderr.write(f"land: fanout failed with exit {result.returncode} (the landing stands)\n")


def tidy(lander: Lander) -> None:
    """After a landing: delete each landed branch locally and on the remote, and its worktree if clean and not here."""
    from land import auto

    assert lander.landed is not None
    head = lander.landed[1]
    for tip in lander.landed[2]:
        source = lander.sources.get(tip.branch)
        if source is None:
            continue
        try:
            for action in auto.cleanup(lander, tip.branch, source, head, Path.cwd()):
                say(f"cleanup: {action}")
        except Abort as error:
            say(f"warning: cleanup of {tip.branch} failed (the landing stands): {error}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    proof: list[str] = []
    if "--record" in argv and "--" in argv:
        cut = argv.index("--")
        argv, proof = argv[:cut], argv[cut + 1 :]
    parser = argparse.ArgumentParser(prog="land", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--version", action="version", version=banner("land"))
    parser.add_argument("branches", nargs="*", help="branches to land, in order (default: the current branch)")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--main", help="target branch (default: the remote's HEAD, else main)")
    parser.add_argument("--dry-run", action="store_true", help="stack and gate, push nothing")
    parser.add_argument(
        "--keep", action="store_true", help="after landing, keep the branch, its remote branch and worktree"
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="land one workstream only if its gate record, /goal check and evidence hold; then clean up",
    )
    rec = parser.add_argument_group("evidence: land --record --outcome TEXT --goal SPEC --expect DIGEST -- COMMAND")
    rec.add_argument("--record", action="store_true", help="run COMMAND on HEAD and record it as the evidence")
    rec.add_argument("--outcome", help="the outcome the evidence proves, in a sentence")
    rec.add_argument("--goal", help="the workstream's goal spec (TOML), relative to the repo root")
    rec.add_argument("--expect", help="the spec's frozen digest, from goal_check.py freeze")
    rec.add_argument("--checker", default="checker/goal_check.py", help="the frozen checker, relative to the root")
    rec.add_argument("--data", action="append", default=[], help="a data file to embed in the record (repeatable)")
    args = parser.parse_args(argv)
    from land import auto

    try:
        lander = Lander(Path.cwd(), args.remote, args.main)
        if args.record:
            if args.auto or args.branches or args.dry_run:
                raise Abort("--record takes no branches, --auto or --dry-run")
            return auto.record(lander, args.outcome, args.goal, args.expect, args.checker, args.data, proof)
        branches = args.branches or [git(["branch", "--show-current"], Path.cwd())]
        if branches == [""]:
            raise Abort("detached HEAD: name the branches to land")
        if args.auto and (len(branches) != 1 or args.dry_run):
            raise Abort("--auto lands exactly one workstream branch, for real")
        lander.acquire()
        try:
            code = auto.run(lander, branches[0]) if args.auto else lander.run(branches, args.dry_run)
        finally:
            lander.release()
        if lander.landed is not None:
            if not args.auto and not args.keep:
                tidy(lander)
            fan_out(lander)
        return code
    except Abort as error:
        say(f"error: {error}")
        if args.auto:
            print(f"NOT LANDED: {error}")
        return 1
