import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAIN = "origin/main"
PUSH = "`git push -u origin HEAD` (pre-push runs the gate); fix what it reports and push again"


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str
    action: str = ""

    def line(self) -> str:
        return f"PASS land: {self.reason}" if self.ok else f"FAIL land: {self.reason}; next: {self.action}"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def rev(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")


def gate_records(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "land" / "gate"


def gated(repo: Path, sha: str) -> bool:
    return bool(sha) and (gate_records(repo) / sha).is_file()


def last_gated_tip(repo: Path, branch: str) -> str:
    records = gate_records(repo)
    named = [
        (fields[0], path.name)
        for path in (records.iterdir() if records.is_dir() else iter(list[Path]()))
        if len(fields := path.read_text(encoding="utf-8").split()) == 2 and fields[1] == f"refs/heads/{branch}"
    ]
    return max(named)[1] if named else ""


def worktrees_of(repo: Path, branch: str) -> list[Path]:
    blocks = git(repo, "worktree", "list", "--porcelain").split("\n\n")
    return [
        Path(block.splitlines()[0].removeprefix("worktree "))
        for block in blocks
        if f"branch refs/heads/{branch}" in block.splitlines()
    ]


def main_checkout(repo: Path) -> Path:
    return Path(git(repo, "worktree", "list", "--porcelain").splitlines()[0].removeprefix("worktree "))


def on_main(repo: Path, tip: str) -> bool:
    if not any(line.startswith("+") for line in git(repo, "cherry", MAIN, tip).splitlines()):
        return True
    merged = git(repo, "merge-tree", "--write-tree", MAIN, tip).splitlines()
    return bool(merged) and merged[0] == git(repo, "rev-parse", f"{MAIN}^{{tree}}")


def check(repo: Path, branch: str) -> Verdict:
    git(repo, "fetch", "--prune", "--quiet", "origin")
    if not rev(repo, MAIN):
        return Verdict(False, f"{MAIN} does not exist here", "`git fetch origin`, then run this again")
    local = rev(repo, f"refs/heads/{branch}")
    remote = rev(repo, f"refs/remotes/origin/{branch}")
    tip = local or remote or last_gated_tip(repo, branch)
    if not tip:
        return Verdict(False, f"{branch} has no branch and no gate record", f"commit on {branch}, then {PUSH}")
    trees = worktrees_of(repo, branch)
    dirty = [tree for tree in trees if git(tree, "status", "--porcelain")]
    if dirty:
        return Verdict(False, f"{branch} has uncommitted changes in {dirty[0]}", f"commit them on {branch}")
    if not on_main(repo, tip):
        if not gated(repo, tip):
            return Verdict(False, f"the gate has not passed on {branch} at {tip[:10]}", PUSH)
        if remote != tip:
            return Verdict(False, f"{branch} at {tip[:10]} passed the gate but is not on origin", PUSH)
        return Verdict(False, f"{branch} at {tip[:10]} passed the gate but is not on {MAIN}", f"`land {branch}`")
    if not gated(repo, tip):
        return Verdict(False, f"{branch} at {tip[:10]} reached {MAIN} with no gate record", PUSH)
    left = [f"worktree {tree}" for tree in trees]
    left += [f"local branch {branch}"] if local else []
    left += [f"origin/{branch}"] if remote else []
    if left:
        steps = [f"git worktree remove {tree}" for tree in trees]
        steps += [f"git branch -D {branch}"] if local else []
        steps += [f"git push origin --delete {branch}"] if remote else []
        cleanup = " && ".join([f"cd {main_checkout(repo)}", *steps])
        return Verdict(False, f"{branch} is on {MAIN} but left behind: {', '.join(left)}", f"`{cleanup}`")
    landed = rev(repo, MAIN)[:10]
    return Verdict(True, f"{branch} is on {MAIN} ({landed}), gated at {tip[:10]}, nothing of it left behind")


def run(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.templateDir="]
    return subprocess.run(["git", *identity, *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def clone(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    run(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    run(tmp_path, "init", "-q", "-b", "main", str(seed))
    run(seed, "commit", "-q", "--allow-empty", "-m", "start")
    run(seed, "push", "-q", str(origin), "main")
    repo = tmp_path / "repo"
    run(tmp_path, "clone", "-q", str(origin), str(repo))
    return repo


def work(repo: Path, branch: str, *texts: str) -> Path:
    tree = repo.parent / branch.replace("/", "-")
    run(repo, "worktree", "add", "-q", "-b", branch, str(tree), "origin/main")
    for text in texts or (branch,):
        (tree / "change.txt").write_text(f"{text}\n", encoding="utf-8")
        run(tree, "add", "change.txt")
        run(tree, "commit", "-q", "-m", text)
    return tree


def push_gated(tree: Path, branch: str) -> str:
    run(tree, "push", "-q", "-u", "origin", "HEAD")
    sha = run(tree, "rev-parse", "HEAD").strip()
    records = gate_records(tree)
    records.mkdir(parents=True, exist_ok=True)
    (records / sha).write_text(f"2026-12-09T00:00:00Z refs/heads/{branch}\n", encoding="utf-8")
    return sha


def land(repo: Path, sha: str, squash: bool = False) -> None:
    base = repo.parent / "land-tree"
    run(repo, "worktree", "add", "-q", "--detach", str(base), "origin/main")
    if squash:
        run(base, "merge", "-q", "--squash", sha)
        run(base, "commit", "-q", "-m", "squashed")
    else:
        run(base, "cherry-pick", f"origin/main..{sha}")
    run(base, "push", "-q", "origin", "HEAD:main")
    run(repo, "worktree", "remove", str(base))


def test_not_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    push_gated(tree, "work/a")
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert "is not on origin/main" in verdict.line()
    assert verdict.line().endswith("next: `land work/a`")


def test_gate_red(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    push_gated(tree, "work/a")
    (tree / "change.txt").write_text("red\n", encoding="utf-8")
    run(tree, "commit", "-q", "-am", "red")
    head = run(tree, "rev-parse", "HEAD").strip()
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert verdict.reason == f"the gate has not passed on work/a at {head[:10]}"
    assert "git push -u origin HEAD" in verdict.action


def test_uncommitted(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    (tree / "more.txt").write_text("x\n", encoding="utf-8")
    assert check(repo, "work/a").reason == f"work/a has uncommitted changes in {tree}"


def test_left_behind(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    land(repo, push_gated(tree, "work/a"))
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert "left behind: worktree" in verdict.reason
    assert "local branch work/a, origin/work/a" in verdict.reason
    assert "git branch -D work/a && git push origin --delete work/a" in verdict.action


def test_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    land(repo, push_gated(tree, "work/a"))
    run(repo, "worktree", "remove", str(tree))
    run(repo, "branch", "-D", "work/a")
    run(repo, "push", "-q", "origin", "--delete", "work/a")
    verdict = check(repo, "work/a")
    assert verdict.ok, verdict.line()
    assert verdict.line().startswith("PASS land: work/a is on origin/main")


def test_landed_then_main_moved_on_the_same_lines(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    land(repo, push_gated(tree, "work/a"))
    later = work(repo, "work/b", "rewritten")
    land(repo, push_gated(later, "work/b"))
    assert "left behind" in check(repo, "work/a").reason


def test_landed_as_a_squash(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a", "one", "two")
    land(repo, push_gated(tree, "work/a"), squash=True)
    assert "left behind" in check(repo, "work/a").reason


def test_never_started(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    assert "has no branch and no gate record" in check(repo, "work/none").reason


def this_branch(cwd: Path) -> str:
    branch = git(cwd, "branch", "--show-current")
    if branch in ("", "main"):
        raise SystemExit("usage: python3 goals/test_land.py <branch> (from main or a detached HEAD, name the branch)")
    return branch


if __name__ == "__main__":
    here = Path.cwd()
    verdict = check(here, sys.argv[1] if len(sys.argv) > 1 else this_branch(here))
    sys.stdout.write(verdict.line() + "\n")
    sys.exit(0 if verdict.ok else 1)
