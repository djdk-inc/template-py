import shutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

import pygit2
import pytest
from pygit2 import Commit, Oid, Repository, Signature
from pygit2.enums import FetchPrune, SortMode

MAIN = "refs/remotes/origin/main"
PUSH = "`git push -u origin HEAD` (pre-push runs the gate); fix what it reports and push again"
USAGE = 64


class State(IntEnum):
    LANDED = 0
    NO_MAIN = 1
    NO_BRANCH = 2
    UNCOMMITTED = 3
    GATE_RED = 4
    NOT_PUSHED = 5
    NOT_LANDED = 6
    UNGATED = 7
    LEFT_BEHIND = 8


@dataclass(frozen=True)
class Landing:
    branch: str
    main: Oid | None
    tip: Oid | None
    local: Oid | None
    remote: Oid | None
    worktrees: tuple[Path, ...]
    dirty: tuple[Path, ...]
    gated: bool
    on_main: bool
    checkout: Path

    @property
    def state(self) -> State:
        if self.main is None:
            return State.NO_MAIN
        if self.tip is None:
            return State.NO_BRANCH
        if self.dirty:
            return State.UNCOMMITTED
        if not self.on_main:
            if not self.gated:
                return State.GATE_RED
            return State.NOT_PUSHED if self.remote != self.tip else State.NOT_LANDED
        if not self.gated:
            return State.UNGATED
        if self.worktrees or self.local or self.remote:
            return State.LEFT_BEHIND
        return State.LANDED

    def cleanup(self) -> str:
        steps = [f"git worktree remove {tree}" for tree in self.worktrees]
        steps += [f"git branch -D {self.branch}"] if self.local else []
        steps += [f"git push origin --delete {self.branch}"] if self.remote else []
        return "`" + " && ".join([f"cd {self.checkout}", *steps]) + "`"

    def next_action(self) -> str:
        return {
            State.LANDED: "none",
            State.NO_MAIN: "`git fetch origin`, then run this again",
            State.NO_BRANCH: f"commit on {self.branch}, then {PUSH}",
            State.UNCOMMITTED: f"commit the changes in {', '.join(map(str, self.dirty))}",
            State.GATE_RED: PUSH,
            State.NOT_PUSHED: PUSH,
            State.NOT_LANDED: f"`land {self.branch}`",
            State.UNGATED: f"{self.branch} reached origin/main without a gate record; say how",
            State.LEFT_BEHIND: self.cleanup(),
        }[self.state]

    def line(self) -> str:
        state = self.state
        verdict = "PASS" if state is State.LANDED else "FAIL"
        tip = str(self.tip)[:10] if self.tip else "none"
        return f"{verdict} land: {self.branch} {state.name.lower()} (tip {tip}); next: {self.next_action()}"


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
    return [
        tree
        for tree in checkouts(repo)
        if not (tree.head_is_unborn or tree.head_is_detached) and tree.head.shorthand == branch
    ]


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


def observe(repo: Repository, branch: str) -> Landing:
    main = commit_at(repo, MAIN)
    local = commit_at(repo, f"refs/heads/{branch}")
    remote = commit_at(repo, f"refs/remotes/origin/{branch}")
    tip = local or remote or last_gated_tip(repo, branch)
    trees = worktrees_of(repo, branch)
    return Landing(
        branch=branch,
        main=main.id if main else None,
        tip=tip.id if tip else None,
        local=local.id if local else None,
        remote=remote.id if remote else None,
        worktrees=tuple(Path(tree.workdir) for tree in trees),
        dirty=tuple(Path(tree.workdir) for tree in trees if tree.status(untracked_files="all")),
        gated=tip is not None and gated(repo, tip.id),
        on_main=main is not None and tip is not None and on_main(repo, main, tip),
        checkout=Path(common(repo).workdir),
    )


def main(argv: list[str], cwd: Path) -> int:
    here = Repository(pygit2.discover_repository(str(cwd)) or str(cwd))
    branch = argv[0] if argv else "" if here.head_is_detached else here.head.shorthand
    if branch in ("", "main"):
        sys.stderr.write("usage: uv run --frozen python goals/test_land.py <branch> (from main, name the branch)\n")
        return USAGE
    landing = observe(here, branch)
    sys.stdout.write(landing.line() + "\n")
    return landing.state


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


def commit(tree: Repository, text: str) -> Oid:
    (Path(tree.workdir) / "change.txt").write_text(f"{text}\n", encoding="utf-8")
    tree.index.add("change.txt")
    tree.index.write()
    return tree.create_commit("HEAD", SIGNATURE, SIGNATURE, text, tree.index.write_tree(), [tree.head.target])


def work(repo: Repository, branch: str, *texts: str) -> Repository:
    start = commit_at(repo, MAIN)
    assert start is not None
    name = branch.replace("/", "-")
    worktree = repo.add_worktree(
        name,
        str(Path(repo.workdir).parent / name),
        repo.branches.local.create(branch, start),
    )
    tree = Repository(worktree.path)
    for text in texts or (branch,):
        commit(tree, text)
    return tree


def head(tree: Repository) -> Oid:
    return tree.head.peel(Commit).id


def push(tree: Repository, branch: str) -> Oid:
    tree.remotes["origin"].push([f"refs/heads/{branch}:refs/heads/{branch}"])
    return head(tree)


def gate(tree: Repository, branch: str) -> Oid:
    records = gate_records(tree)
    records.mkdir(parents=True, exist_ok=True)
    (records / str(head(tree))).write_text(f"2026-12-09T00:00:00Z refs/heads/{branch}\n", encoding="utf-8")
    return head(tree)


def push_gated(tree: Repository, branch: str) -> Oid:
    gate(tree, branch)
    return push(tree, branch)


def land(repo: Repository, sha: Oid, squash: bool = False) -> Oid:
    origin = Repository(repo.remotes["origin"].url or "")
    start = origin.references["refs/heads/main"].peel(Commit)
    tip = origin[sha].peel(Commit)
    picks = [tip] if squash else own_commits(origin, tip.id, origin.merge_base(start.id, tip.id))
    landed = start
    for pick in picks:
        merged = (
            origin.merge_commits(landed, pick)
            if squash
            else origin.merge_trees(pick.parents[0].tree, landed.tree, pick.tree)
        )
        created = origin.create_commit(
            None,
            SIGNATURE,
            SIGNATURE,
            pick.message,
            merged.write_tree(origin),
            [landed.id],
        )
        landed = origin[created].peel(Commit)
    origin.references["refs/heads/main"].set_target(landed.id)
    fetch(repo)
    return landed.id


def clean_up(repo: Repository, tree: Repository, branch: str) -> None:
    shutil.rmtree(tree.workdir)
    repo.lookup_worktree(branch.replace("/", "-")).prune(True)
    repo.branches.local.delete(branch)
    repo.remotes["origin"].push([f":refs/heads/{branch}"])


def test_no_main(tmp_path: Path) -> None:
    repo = pygit2.init_repository(str(tmp_path / "alone"), initial_head="main")
    seen = observe(repo, "work/a")
    assert seen.main is None
    assert seen.state is State.NO_MAIN


def test_never_started(tmp_path: Path) -> None:
    seen = observe(clone(tmp_path), "work/none")
    assert (seen.tip, seen.local, seen.remote, seen.worktrees) == (None, None, None, ())
    assert seen.state is State.NO_BRANCH


def test_uncommitted(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    (Path(tree.workdir) / "more.txt").write_text("x\n", encoding="utf-8")
    seen = observe(repo, "work/a")
    assert seen.dirty == (Path(tree.workdir),)
    assert seen.state is State.UNCOMMITTED


def test_gate_red(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    pushed = push_gated(tree, "work/a")
    red = commit(tree, "red")
    seen = observe(repo, "work/a")
    assert (seen.tip, seen.remote, seen.gated, seen.on_main) == (
        red,
        pushed,
        False,
        False,
    )
    assert seen.state is State.GATE_RED


def test_not_pushed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = gate(work(repo, "work/a"), "work/a")
    seen = observe(repo, "work/a")
    assert (seen.tip, seen.remote, seen.gated) == (tip, None, True)
    assert seen.state is State.NOT_PUSHED


def test_not_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = push_gated(work(repo, "work/a"), "work/a")
    seen = observe(repo, "work/a")
    assert (seen.tip, seen.remote, seen.gated, seen.on_main) == (tip, tip, True, False)
    assert seen.state is State.NOT_LANDED


def test_landed_without_the_gate(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push(work(repo, "work/a"), "work/a"))
    seen = observe(repo, "work/a")
    assert (seen.on_main, seen.gated) == (True, False)
    assert seen.state is State.UNGATED


def test_left_behind(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    tip = push_gated(tree, "work/a")
    land(repo, tip)
    seen = observe(repo, "work/a")
    assert (seen.on_main, seen.gated) == (True, True)
    assert (seen.worktrees, seen.local, seen.remote) == (
        (Path(tree.workdir),),
        tip,
        tip,
    )
    assert seen.state is State.LEFT_BEHIND


def test_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    tip = push_gated(tree, "work/a")
    landed = land(repo, tip)
    clean_up(repo, tree, "work/a")
    seen = observe(repo, "work/a")
    assert (seen.tip, seen.main, seen.local, seen.remote, seen.worktrees) == (
        tip,
        landed,
        None,
        None,
        (),
    )
    assert (seen.on_main, seen.gated) == (True, True)
    assert seen.state is State.LANDED


def test_landed_then_main_moved_on_the_same_lines(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push_gated(work(repo, "work/a"), "work/a"))
    land(repo, push_gated(work(repo, "work/b", "rewritten"), "work/b"))
    assert observe(repo, "work/a").on_main


def test_landed_as_a_squash(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = push_gated(work(repo, "work/a", "one", "two"), "work/a")
    landed = land(repo, tip, squash=True)
    assert repo[landed].peel(Commit).parents[0].id != tip
    assert observe(repo, "work/a").on_main


def test_exit_code_is_the_state(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = clone(tmp_path)
    tree = work(repo, "work/a")
    tip = push_gated(tree, "work/a")
    assert main([], Path(tree.workdir)) == State.NOT_LANDED
    land(repo, tip)
    clean_up(repo, tree, "work/a")
    assert main(["work/a"], Path(repo.workdir)) == State.LANDED
    assert main([], Path(repo.workdir)) == USAGE
    lines = capsys.readouterr().out.splitlines()
    assert [line.split(" ", 3)[:3] for line in lines] == [
        ["FAIL", "land:", "work/a"],
        ["PASS", "land:", "work/a"],
    ]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path.cwd()))
