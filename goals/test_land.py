import shutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pygit2
from pygit2 import Commit, Oid, Repository, Signature
from pygit2.enums import FetchPrune, SortMode

MAIN = "refs/remotes/origin/main"
PUSH = "`git push -u origin HEAD` (pre-push runs the gate); fix what it reports and push again"


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str
    action: str = ""

    def line(self) -> str:
        return f"PASS land: {self.reason}" if self.ok else f"FAIL land: {self.reason}; next: {self.action}"


def common(repo: Repository) -> Repository:
    pointer = Path(repo.path) / "commondir"
    return Repository(str((Path(repo.path) / pointer.read_text().strip()).resolve())) if pointer.is_file() else repo


def commit_at(repo: Repository, ref: str) -> Commit | None:
    found = repo.references.get(ref)
    return found.peel(Commit) if found is not None else None


def gate_records(repo: Repository) -> Path:
    return Path(common(repo).path) / "land" / "gate"


def gated(repo: Repository, sha: Oid) -> bool:
    return (gate_records(repo) / str(sha)).is_file()


def last_gated_tip(repo: Repository, branch: str) -> Commit | None:
    records = gate_records(repo)
    named = [
        (fields[0], path.name)
        for path in (records.iterdir() if records.is_dir() else iter(list[Path]()))
        if len(fields := path.read_text(encoding="utf-8").split()) == 2 and fields[1] == f"refs/heads/{branch}"
    ]
    found = repo.get(max(named)[1]) if named else None
    return found.peel(Commit) if found is not None else None


def checkouts(repo: Repository) -> Iterator[Repository]:
    main = common(repo)
    yield main
    for name in main.list_worktrees():
        worktree = main.lookup_worktree(name)
        if not worktree.is_prunable:
            yield Repository(worktree.path)


def worktrees_of(repo: Repository, branch: str) -> list[Repository]:
    return [tree for tree in checkouts(repo) if not tree.head_is_detached and tree.head.shorthand == branch]


def own_commits(repo: Repository, tip: Oid, base: Oid | None) -> list[Commit]:
    walker = repo.walk(tip, SortMode.TOPOLOGICAL | SortMode.REVERSE)
    if base is not None:
        walker.hide(base)
    return [commit for commit in walker if len(commit.parents) <= 1]


def patch_id(repo: Repository, commit: Commit) -> Oid:
    if not commit.parents:
        return commit.tree.diff_to_tree(swap=True).patchid
    return repo.diff(commit.parents[0], commit).patchid


def on_main(repo: Repository, main: Commit, tip: Commit) -> bool:
    base = repo.merge_base(main.id, tip.id)
    upstream = {patch_id(repo, commit) for commit in own_commits(repo, main.id, base)}
    if all(patch_id(repo, commit) in upstream for commit in own_commits(repo, tip.id, base)):
        return True
    merged = repo.merge_commits(main, tip)
    return merged.conflicts is None and merged.write_tree(repo) == main.tree_id


def fetch(repo: Repository) -> None:
    repo.remotes["origin"].fetch(prune=FetchPrune.PRUNE)


def check(repo: Repository, branch: str) -> Verdict:
    main = commit_at(repo, MAIN)
    if main is None:
        return Verdict(False, "origin/main does not exist here", "`git fetch origin`, then run this again")
    local = commit_at(repo, f"refs/heads/{branch}")
    remote = commit_at(repo, f"refs/remotes/origin/{branch}")
    tip = local or remote or last_gated_tip(repo, branch)
    if tip is None:
        return Verdict(False, f"{branch} has no branch and no gate record", f"commit on {branch}, then {PUSH}")
    trees = worktrees_of(repo, branch)
    dirty = [tree for tree in trees if tree.status(untracked_files="all")]
    if dirty:
        return Verdict(
            False, f"{branch} has uncommitted changes in {Path(dirty[0].workdir)}", f"commit them on {branch}"
        )
    short = str(tip.id)[:10]
    if not on_main(repo, main, tip):
        if not gated(repo, tip.id):
            return Verdict(False, f"the gate has not passed on {branch} at {short}", PUSH)
        if remote is None or remote.id != tip.id:
            return Verdict(False, f"{branch} at {short} passed the gate but is not on origin", PUSH)
        return Verdict(False, f"{branch} at {short} passed the gate but is not on origin/main", f"`land {branch}`")
    if not gated(repo, tip.id):
        return Verdict(False, f"{branch} at {short} reached origin/main with no gate record", PUSH)
    left = [f"worktree {Path(tree.workdir)}" for tree in trees]
    left += [f"local branch {branch}"] if local else []
    left += [f"origin/{branch}"] if remote else []
    if left:
        steps = [f"git worktree remove {Path(tree.workdir)}" for tree in trees]
        steps += [f"git branch -D {branch}"] if local else []
        steps += [f"git push origin --delete {branch}"] if remote else []
        cleanup = " && ".join([f"cd {Path(common(repo).workdir)}", *steps])
        return Verdict(False, f"{branch} is on origin/main but left behind: {', '.join(left)}", f"`{cleanup}`")
    return Verdict(
        True, f"{branch} is on origin/main ({str(main.id)[:10]}), gated at {short}, nothing of it left behind"
    )


SIGNATURE = Signature("t", "t@example.invalid")


def clone(tmp_path: Path) -> Repository:
    origin = pygit2.init_repository(str(tmp_path / "origin.git"), bare=True, initial_head="main")
    empty = origin.TreeBuilder().write()
    origin.create_commit("refs/heads/main", SIGNATURE, SIGNATURE, "start", empty, [])
    repo = pygit2.init_repository(str(tmp_path / "repo"), initial_head="main")
    repo.remotes.create("origin", str(tmp_path / "origin.git"))
    fetch(repo)
    start = commit_at(repo, MAIN)
    assert start is not None
    repo.branches.local.create("main", start)
    return repo


def commit(tree: Repository, text: str) -> None:
    (Path(tree.workdir) / "change.txt").write_text(f"{text}\n", encoding="utf-8")
    tree.index.add("change.txt")
    tree.index.write()
    tree.create_commit("HEAD", SIGNATURE, SIGNATURE, text, tree.index.write_tree(), [tree.head.target])


def work(repo: Repository, branch: str, *texts: str) -> Repository:
    start = commit_at(repo, MAIN)
    assert start is not None
    name = branch.replace("/", "-")
    worktree = repo.add_worktree(name, str(Path(repo.workdir).parent / name), repo.branches.local.create(branch, start))
    tree = Repository(worktree.path)
    for text in texts or (branch,):
        commit(tree, text)
    return tree


def push_gated(tree: Repository, branch: str) -> Oid:
    tree.remotes["origin"].push([f"refs/heads/{branch}:refs/heads/{branch}"])
    records = gate_records(tree)
    records.mkdir(parents=True, exist_ok=True)
    sha = tree.head.peel(Commit).id
    (records / str(sha)).write_text(f"2026-12-09T00:00:00Z refs/heads/{branch}\n", encoding="utf-8")
    return sha


def land(repo: Repository, sha: Oid, squash: bool = False) -> None:
    origin = Repository(repo.remotes["origin"].url or "")
    main = origin.references["refs/heads/main"].peel(Commit)
    tip = origin[sha].peel(Commit)
    picks = [tip] if squash else own_commits(origin, tip.id, origin.merge_base(main.id, tip.id))
    head = main
    for pick in picks:
        merged = (
            origin.merge_commits(head, pick)
            if squash
            else origin.merge_trees(pick.parents[0].tree, head.tree, pick.tree)
        )
        landed = origin.create_commit(None, SIGNATURE, SIGNATURE, pick.message, merged.write_tree(origin), [head.id])
        head = origin[landed].peel(Commit)
    origin.references["refs/heads/main"].set_target(head.id)
    fetch(repo)


def clean_up(repo: Repository, tree: Repository, branch: str) -> None:
    name = branch.replace("/", "-")
    shutil.rmtree(tree.workdir)
    repo.lookup_worktree(name).prune(True)
    repo.branches.local.delete(branch)
    repo.remotes["origin"].push([f":refs/heads/{branch}"])


def test_not_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    push_gated(work(repo, "work/a"), "work/a")
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert "is not on origin/main" in verdict.line()
    assert verdict.line().endswith("next: `land work/a`")


def test_gate_red(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    push_gated(tree, "work/a")
    commit(tree, "red")
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert verdict.reason == f"the gate has not passed on work/a at {str(tree.head.target)[:10]}"
    assert "git push -u origin HEAD" in verdict.action


def test_uncommitted(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    (Path(tree.workdir) / "more.txt").write_text("x\n", encoding="utf-8")
    assert check(repo, "work/a").reason == f"work/a has uncommitted changes in {Path(tree.workdir)}"


def test_left_behind(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push_gated(work(repo, "work/a"), "work/a"))
    verdict = check(repo, "work/a")
    assert not verdict.ok
    assert "left behind: worktree" in verdict.reason
    assert "local branch work/a, origin/work/a" in verdict.reason
    assert "git branch -D work/a && git push origin --delete work/a" in verdict.action


def test_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    land(repo, push_gated(tree, "work/a"))
    clean_up(repo, tree, "work/a")
    verdict = check(repo, "work/a")
    assert verdict.ok, verdict.line()
    assert verdict.line().startswith("PASS land: work/a is on origin/main")


def test_landed_then_main_moved_on_the_same_lines(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push_gated(work(repo, "work/a"), "work/a"))
    land(repo, push_gated(work(repo, "work/b", "rewritten"), "work/b"))
    assert "left behind" in check(repo, "work/a").reason


def test_landed_as_a_squash(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push_gated(work(repo, "work/a", "one", "two"), "work/a"), squash=True)
    assert "left behind" in check(repo, "work/a").reason


def test_never_started(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    assert "has no branch and no gate record" in check(repo, "work/none").reason


if __name__ == "__main__":
    here = Repository(pygit2.discover_repository(str(Path.cwd())) or ".")
    named = sys.argv[1] if len(sys.argv) > 1 else "" if here.head_is_detached else here.head.shorthand
    if named in ("", "main"):
        raise SystemExit("usage: uv run --frozen python goals/test_land.py <branch> (from main, name the branch)")
    verdict = check(here, named)
    sys.stdout.write(verdict.line() + "\n")
    sys.exit(0 if verdict.ok else 1)
