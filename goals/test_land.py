import shutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntEnum
from pathlib import Path

import pygit2
from pygit2 import Branch, Commit, Oid, Repository, Signature
from pygit2.enums import FetchPrune, SortMode

LAND_GATE_RECORDS = Path("land") / "gate"
WORKTREE_COMMONDIR_FILE = "commondir"
USAGE = 64


class State(IntEnum):
    LANDED = 0
    NO_TRUNK = 1
    NO_BRANCH = 2
    UNCOMMITTED = 3
    GATE_RED = 4
    NOT_PUSHED = 5
    NOT_LANDED = 6
    UNGATED = 7
    LEFT_BEHIND = 8


@dataclass(frozen=True)
class Trunk:
    remote: str
    name: str
    commit: Commit


@dataclass(frozen=True)
class Landing:
    branch: str
    remote: str
    trunk: Oid | None
    tip: Oid | None
    local: Oid | None
    pushed: Oid | None
    worktrees: tuple[Path, ...]
    dirty: tuple[Path, ...]
    gated: bool
    on_trunk: bool
    checkout: Path

    @property
    def state(self) -> State:
        if self.trunk is None:
            return State.NO_TRUNK
        if self.tip is None:
            return State.NO_BRANCH
        if self.dirty:
            return State.UNCOMMITTED
        if not self.on_trunk:
            if not self.gated:
                return State.GATE_RED
            return State.NOT_PUSHED if self.pushed != self.tip else State.NOT_LANDED
        if not self.gated:
            return State.UNGATED
        if self.worktrees or self.local or self.pushed:
            return State.LEFT_BEHIND
        return State.LANDED

    def cleanup_commands(self) -> list[str]:
        steps = [f"git worktree remove {tree}" for tree in self.worktrees]
        steps += [f"git branch -D {self.branch}"] if self.local else []
        steps += [f"git push {self.remote} --delete {self.branch}"] if self.pushed else []
        return [f"git -C {self.checkout} {step.removeprefix('git ')}" for step in steps]

    def cleanup(self) -> str:
        return "`" + " && ".join(self.cleanup_commands()) + "`"

    def next_action(self) -> str:
        push = f"`git push -u {self.remote} HEAD` (pre-push runs the gate); fix what it reports and push again"
        return {
            State.LANDED: "none",
            State.NO_TRUNK: f"`git remote set-head {self.remote or '<remote>'} --auto`, then run this again",
            State.NO_BRANCH: f"commit on {self.branch}, then {push}",
            State.UNCOMMITTED: f"commit the changes in {', '.join(map(str, self.dirty))}",
            State.GATE_RED: push,
            State.NOT_PUSHED: push,
            State.NOT_LANDED: f"`land {self.branch}`",
            State.UNGATED: f"{self.branch} reached the trunk without a gate record; say how",
            State.LEFT_BEHIND: self.cleanup(),
        }[self.state]

    def line(self) -> str:
        state = self.state
        verdict = "PASS" if state is State.LANDED else "FAIL"
        tip = str(self.tip)[:10] if self.tip else "none"
        return f"{verdict} land: {self.branch} {state.name.lower()} (tip {tip}); next: {self.next_action()}"


def common(repo: Repository) -> Repository:
    pointer = Path(repo.path) / WORKTREE_COMMONDIR_FILE
    return Repository(str((Path(repo.path) / pointer.read_text().strip()).resolve())) if pointer.is_file() else repo


def remote_names(repo: Repository) -> list[str]:
    return [name for name in repo.remotes.names() if name]


def find_trunk(repo: Repository) -> Trunk | None:
    for remote in remote_names(repo):
        head = repo.branches.remote.get(f"{remote}/HEAD")
        if head is not None:
            target = head.resolve()
            return Trunk(remote, target.shorthand.removeprefix(f"{remote}/"), target.peel(Commit))
    return None


def commit_of(branch: Branch | None) -> Commit | None:
    return branch.peel(Commit) if branch is not None else None


def gate_records(repo: Repository) -> Path:
    return Path(common(repo).path) / LAND_GATE_RECORDS


def gated(repo: Repository, sha: Oid) -> bool:
    return (gate_records(repo) / str(sha)).is_file()


def last_gated_tip(repo: Repository, branch: str) -> Commit | None:
    records = gate_records(repo)
    named = [
        (fields[0], path.name)
        for path in (records.iterdir() if records.is_dir() else iter(list[Path]()))
        if (fields := path.read_text(encoding="utf-8").split())[1:] == [branch]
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


def on_trunk(repo: Repository, trunk: Commit, tip: Commit) -> bool:
    base = repo.merge_base(trunk.id, tip.id)
    upstream = {patch_id(repo, commit) for commit in own_commits(repo, trunk.id, base)}
    if all(patch_id(repo, commit) in upstream for commit in own_commits(repo, tip.id, base)):
        return True
    merged = repo.merge_commits(trunk, tip)
    return merged.conflicts is None and merged.write_tree(repo) == trunk.tree_id


def observe(repo: Repository, branch: str) -> Landing:
    trunk = find_trunk(repo)
    remote = trunk.remote if trunk else next(iter(remote_names(repo)), "")
    local = commit_of(repo.branches.local.get(branch))
    pushed = commit_of(repo.branches.remote.get(f"{remote}/{branch}"))
    tip = local or pushed or last_gated_tip(repo, branch)
    trees = worktrees_of(repo, branch)
    return Landing(
        branch=branch,
        remote=remote,
        trunk=trunk.commit.id if trunk else None,
        tip=tip.id if tip else None,
        local=local.id if local else None,
        pushed=pushed.id if pushed else None,
        worktrees=tuple(Path(tree.workdir) for tree in trees),
        dirty=tuple(Path(tree.workdir) for tree in trees if tree.status(untracked_files="all")),
        gated=tip is not None and gated(repo, tip.id),
        on_trunk=trunk is not None and tip is not None and on_trunk(repo, trunk.commit, tip),
        checkout=Path(common(repo).workdir),
    )


def main(argv: list[str], cwd: Path) -> int:
    here = Repository(pygit2.discover_repository(str(cwd)) or str(cwd))
    trunk = find_trunk(here)
    branch = argv[0] if argv else "" if here.head_is_detached else here.head.shorthand
    if branch in ("", trunk.name if trunk else ""):
        sys.stderr.write(f"usage: {Path(__file__).name} <branch>: name the branch when on the trunk or detached\n")
        return USAGE
    landing = observe(here, branch)
    sys.stdout.write(landing.line() + "\n")
    return landing.state


TRUNK = "main"
REMOTE = "origin"
BRANCH = "work/a"
CHANGED = "change.txt"
UNTRACKED = "untracked.txt"
SIGNATURE = Signature("test", "test@example.invalid")


def fetch(repo: Repository) -> None:
    repo.remotes[REMOTE].fetch(prune=FetchPrune.PRUNE)


def clone(tmp_path: Path) -> Repository:
    origin = pygit2.init_repository(str(tmp_path / "origin.git"), bare=True, initial_head=TRUNK)
    origin.create_commit("HEAD", SIGNATURE, SIGNATURE, "start", origin.TreeBuilder().write(), [])
    repo = pygit2.init_repository(str(tmp_path / "repo"), initial_head=TRUNK)
    repo.remotes.create(REMOTE, origin.path)
    fetch(repo)
    tracked = repo.branches.remote[f"{REMOTE}/{TRUNK}"]
    repo.references.create(f"refs/remotes/{REMOTE}/HEAD", tracked.name)
    repo.branches.local.create(TRUNK, tracked.peel(Commit))
    return repo


def origin_of(repo: Repository) -> Repository:
    return Repository(repo.remotes[REMOTE].url or "")


def commit(tree: Repository, text: str) -> Oid:
    (Path(tree.workdir) / CHANGED).write_text(f"{text}\n", encoding="utf-8")
    tree.index.add(CHANGED)
    tree.index.write()
    return tree.create_commit("HEAD", SIGNATURE, SIGNATURE, text, tree.index.write_tree(), [tree.head.target])


def work(repo: Repository, *texts: str, branch: str = BRANCH) -> Repository:
    trunk = find_trunk(repo)
    assert trunk is not None
    name = branch.replace("/", "-")
    created = repo.branches.local.create(branch, trunk.commit)
    tree = Repository(repo.add_worktree(name, str(Path(repo.workdir).parent / name), created).path)
    for text in texts or (branch,):
        commit(tree, text)
    return tree


def tip_of(tree: Repository) -> Oid:
    return tree.head.peel(Commit).id


def push(tree: Repository) -> Oid:
    tree.remotes[REMOTE].push([f"{tree.head.name}:{tree.head.name}"])
    return tip_of(tree)


def gate(tree: Repository) -> Oid:
    records = gate_records(tree)
    records.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    (records / str(tip_of(tree))).write_text(f"{stamp} {tree.head.shorthand}\n", encoding="utf-8")
    return tip_of(tree)


def push_gated(tree: Repository) -> Oid:
    gate(tree)
    return push(tree)


def land(repo: Repository, sha: Oid, squash: bool = False) -> Oid:
    origin = origin_of(repo)
    start = origin.head.peel(Commit)
    tip = origin[sha].peel(Commit)
    picks = [tip] if squash else own_commits(origin, tip.id, origin.merge_base(start.id, tip.id))
    landed = start
    for pick in picks:
        merged = (
            origin.merge_commits(landed, pick)
            if squash
            else origin.merge_trees(pick.parents[0].tree, landed.tree, pick.tree)
        )
        created = origin.create_commit(None, SIGNATURE, SIGNATURE, pick.message, merged.write_tree(origin), [landed.id])
        landed = origin[created].peel(Commit)
    origin.references[origin.head.name].set_target(landed.id)
    fetch(repo)
    return landed.id


def clean_up(repo: Repository, tree: Repository) -> None:
    branch = repo.branches.local[tree.head.shorthand]
    shutil.rmtree(tree.workdir)
    repo.lookup_worktree(Path(tree.workdir).name).prune(True)
    repo.remotes[REMOTE].push([f":{branch.name}"])
    branch.delete()


def test_no_trunk(tmp_path: Path) -> None:
    seen = observe(pygit2.init_repository(str(tmp_path / "alone"), initial_head=TRUNK), BRANCH)
    assert (seen.trunk, seen.remote) == (None, "")
    assert seen.state is State.NO_TRUNK


def test_never_started(tmp_path: Path) -> None:
    seen = observe(clone(tmp_path), BRANCH)
    assert (seen.tip, seen.local, seen.pushed, seen.worktrees) == (None, None, None, ())
    assert seen.state is State.NO_BRANCH


def test_uncommitted(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    (Path(tree.workdir) / UNTRACKED).write_text("x\n", encoding="utf-8")
    seen = observe(repo, BRANCH)
    assert seen.dirty == (Path(tree.workdir),)
    assert seen.state is State.UNCOMMITTED


def test_gate_red(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    pushed = push_gated(tree)
    red = commit(tree, "red")
    seen = observe(repo, BRANCH)
    assert (seen.tip, seen.pushed, seen.gated, seen.on_trunk) == (red, pushed, False, False)
    assert seen.state is State.GATE_RED


def test_not_pushed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = gate(work(repo))
    seen = observe(repo, BRANCH)
    assert (seen.tip, seen.pushed, seen.gated) == (tip, None, True)
    assert seen.state is State.NOT_PUSHED


def test_not_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = push_gated(work(repo))
    seen = observe(repo, BRANCH)
    assert (seen.tip, seen.pushed, seen.gated, seen.on_trunk) == (tip, tip, True, False)
    assert seen.state is State.NOT_LANDED


def test_landed_without_the_gate(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push(work(repo)))
    seen = observe(repo, BRANCH)
    assert (seen.on_trunk, seen.gated) == (True, False)
    assert seen.state is State.UNGATED


def test_left_behind(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    tip = push_gated(tree)
    land(repo, tip)
    seen = observe(repo, BRANCH)
    assert (seen.on_trunk, seen.gated) == (True, True)
    assert (seen.worktrees, seen.local, seen.pushed) == ((Path(tree.workdir),), tip, tip)
    assert seen.state is State.LEFT_BEHIND


def test_landed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    tip = push_gated(tree)
    landed = land(repo, tip)
    clean_up(repo, tree)
    seen = observe(repo, BRANCH)
    assert (seen.tip, seen.trunk, seen.local, seen.pushed, seen.worktrees) == (tip, landed, None, None, ())
    assert (seen.on_trunk, seen.gated) == (True, True)
    assert seen.state is State.LANDED


def test_landed_then_trunk_moved_on_the_same_lines(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    land(repo, push_gated(work(repo)))
    land(repo, push_gated(work(repo, "rewritten", branch="work/b")))
    assert observe(repo, BRANCH).on_trunk


def test_landed_as_a_squash(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tip = push_gated(work(repo, "one", "two"))
    landed = land(repo, tip, squash=True)
    assert repo[landed].peel(Commit).parents[0].id != tip
    assert observe(repo, BRANCH).on_trunk


def test_the_trunk_comes_from_the_remote_head(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    trunk = find_trunk(repo)
    assert trunk is not None
    assert (trunk.remote, trunk.name, trunk.commit.id) == (REMOTE, TRUNK, origin_of(repo).head.target)


def test_exit_code_is_the_state(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    tip = push_gated(tree)
    assert main([], Path(tree.workdir)) == State.NOT_LANDED
    land(repo, tip)
    clean_up(repo, tree)
    assert main([BRANCH], Path(repo.workdir)) == State.LANDED
    assert main([], Path(repo.workdir)) == USAGE


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path.cwd()))
