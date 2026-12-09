import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest
from pygit2 import Blob, Commit, Repository

from goals.test_land import (
    BRANCH,
    REMOTE,
    SIGNATURE,
    TRUNK,
    UNTRACKED,
    State,
    clean_up,
    clone,
    gate,
    land,
    main,
    observe,
    origin_of,
    push,
    tip_of,
    work,
)

ROOT = Path(__file__).resolve().parent.parent
FR = "FR-3"
TITLE = "Work is merged and landed"
VERDICT = (
    f"{FR}: `goals/test_land.py <branch>` exits 0 only when the branch's change is on the trunk, passed the gate, "
    "and no worktree, local branch or pushed branch is left; every other state exits with its own code and names "
    "the next action."
)
TRUNK_ONLY_THROUGH_LAND = (
    f"{FR}: A push to the trunk from anywhere but `land`'s scratch tree is refused, and with no remote `HEAD` every "
    "push is refused before the gate runs."
)
RECORD = (
    f"{FR}: A green push of a clean `HEAD` records the pushed branch, and the land test still finds that record "
    "after the branch is deleted."
)
STOP = (
    f"{FR}: The Stop hook, with only git, cat and tr on `PATH`, blocks a session's first stop on a branch other than "
    "the trunk and lets the next one through; on the trunk, or without `goals/test_land.py`, it stays quiet."
)
RELEASE = (
    f"{FR}: `scripts/release.py` moves the trunk only through `land`: it bumps the version on a `release/vX.Y.Z` "
    "branch, lands it, tags the landed commit, and deletes the branch."
)
ZERO_INTERRUPTS = (
    f"{FR}: A session given the `/goal` line in `goals/land.md` takes a trivial change from branch to landed with "
    "zero interrupts."
)
ACCEPTANCE = (VERDICT, TRUNK_ONLY_THROUGH_LAND, RECORD, STOP, RELEASE, ZERO_INTERRUPTS)
NULL = "0" * 40
FIXTURE_VERSION, RELEASED_VERSION = "41.0.0", "41.0.1"
GOAL_COMMAND = re.compile(r"`([^`]+)`")


def named(line: str) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("acceptance", [line], ids=[line])


def hooks(tmp_path: Path) -> Path:
    scripts = tmp_path / "hooks"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts" / "pre-push", scripts / "pre-push")
    (scripts / "gate").write_text('#!/bin/sh\ncat >/dev/null\ntouch "$(git rev-parse --git-common-dir)/gate-ran"\n')
    (scripts / "gate").chmod(0o755)
    return scripts


def pre_push(scripts: Path, cwd: Path, local: str, sha: str, remote_ref: str) -> int:
    stdin = f"{local} {sha} {remote_ref} {NULL}\n"
    return subprocess.run(
        ["bash", str(scripts / "pre-push"), REMOTE, "url"], cwd=cwd, input=stdin, text=True, capture_output=True
    ).returncode


def gate_ran(repo: Repository) -> bool:
    ran = Path(repo.path) / "gate-ran"
    found = ran.exists()
    ran.unlink(missing_ok=True)
    return found


def settings_commands() -> list[str]:
    settings = cast(dict[str, Any], json.loads((ROOT / ".claude" / "settings.json").read_text()))
    groups = cast(dict[str, list[dict[str, Any]]], settings["hooks"])
    return [str(h["command"]) for event in groups.values() for g in event for h in g["hooks"]]


def git_only_path(tmp_path: Path) -> str:
    bin_dir = tmp_path / "git-only"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("git", "cat", "tr"):
        found = shutil.which(tool)
        assert found, tool
        if not (bin_dir / tool).exists():
            (bin_dir / tool).symlink_to(found)
    return str(bin_dir)


def stop(cwd: Path, tmp_path: Path, active: bool = False) -> tuple[int, bool]:
    (command,) = [c for c in settings_commands() if "goals/test_land.py" in c]
    event = {"hook_event_name": "Stop", "stop_hook_active": active, "cwd": str(cwd)}
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        input=json.dumps(event),
        cwd=cwd,
        env={**os.environ, "PATH": git_only_path(tmp_path)},
        capture_output=True,
        text=True,
    )
    return result.returncode, result.stderr != ""


def guard_denies(command: str) -> bool:
    event = {"tool_name": "Bash", "tool_input": {"command": command}}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "hooks" / "guard.py")],
        input=json.dumps(event),
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    output = cast(dict[str, Any], json.loads(result.stdout)) if result.stdout.strip() else {}
    return cast(dict[str, Any], output.get("hookSpecificOutput", {})).get("permissionDecision") == "deny"


def acceptance_lines(product: str) -> list[str]:
    block = product.split(f": {TITLE}\n", 1)[1].split("\n### ", 1)[0]
    listed = block.split("- **Acceptance:**\n", 1)[1].split("\n- **", 1)[0]
    return [f"{FR}: {line.removeprefix('  - ')}" for line in listed.splitlines()]


def test_every_acceptance_line_of_the_fr_has_its_test() -> None:
    assert acceptance_lines((ROOT / "PRODUCT.md").read_text(encoding="utf-8")) == list(ACCEPTANCE)


@named(VERDICT)
def test_the_verdict_is_the_exit_code(tmp_path: Path, acceptance: str) -> None:
    repo = clone(tmp_path)
    seen = [(main([BRANCH], Path(repo.workdir)), observe(repo, BRANCH).next_action() != "")]
    tree = work(repo)
    here = Path(tree.workdir)
    (here / UNTRACKED).write_text("x\n", encoding="utf-8")
    seen.append((main([], here), observe(repo, BRANCH).next_action() != ""))
    (here / UNTRACKED).unlink()
    seen.append((main([], here), observe(repo, BRANCH).next_action() != ""))
    gate(tree)
    seen.append((main([], here), observe(repo, BRANCH).next_action() != ""))
    tip = push(tree)
    seen.append((main([], here), observe(repo, BRANCH).next_action() != ""))
    land(repo, tip)
    seen.append((main([], here), observe(repo, BRANCH).next_action() != ""))
    clean_up(repo, tree)
    seen.append((main([BRANCH], Path(repo.workdir)), observe(repo, BRANCH).cleanup_commands() == []))
    assert seen == [
        (State.NO_BRANCH, True),
        (State.UNCOMMITTED, True),
        (State.GATE_RED, True),
        (State.NOT_PUSHED, True),
        (State.NOT_LANDED, True),
        (State.LEFT_BEHIND, True),
        (State.LANDED, True),
    ]


@named(TRUNK_ONLY_THROUGH_LAND)
def test_the_trunk_moves_only_through_land(tmp_path: Path, acceptance: str) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    here = Path(tree.workdir)
    tip = str(tip_of(tree))
    scripts = hooks(tmp_path)
    to_trunk = f"refs/heads/{TRUNK}"
    assert (pre_push(scripts, here, "HEAD", tip, to_trunk), gate_ran(repo)) == (1, False)
    assert (pre_push(scripts, here, "(delete)", NULL, to_trunk), gate_ran(repo)) == (1, False)
    land_tree = Path(repo.path) / "land" / "tree"
    land_tree.parent.mkdir()
    repo.add_worktree("land-tree", str(land_tree))
    assert (pre_push(scripts, land_tree, to_trunk, tip, to_trunk), gate_ran(repo)) == (0, True)
    repo.references.delete(f"refs/remotes/{REMOTE}/HEAD")
    assert (pre_push(scripts, here, "HEAD", tip, f"refs/heads/{BRANCH}"), gate_ran(repo)) == (1, False)


@named(RECORD)
def test_the_gate_record_outlives_the_branch(tmp_path: Path, acceptance: str) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    tip = tip_of(tree)
    assert pre_push(hooks(tmp_path), Path(tree.workdir), "HEAD", str(tip), f"refs/heads/{BRANCH}") == 0
    assert (Path(repo.path) / "land" / "gate" / str(tip)).read_text().split()[1:] == [BRANCH]
    land(repo, push(tree))
    clean_up(repo, tree)
    seen = observe(repo, BRANCH)
    assert (seen.tip, seen.local, seen.pushed, seen.gated, seen.state) == (tip, None, None, True, State.LANDED)


@named(STOP)
def test_the_stop_hook_nudges_once_off_the_trunk(tmp_path: Path, acceptance: str) -> None:
    repo = clone(tmp_path)
    tree = work(repo)
    here = Path(tree.workdir)
    assert stop(here, tmp_path) == (0, False)
    (here / "goals").mkdir()
    (here / "goals" / "test_land.py").write_text("")
    assert [stop(here, tmp_path), stop(here, tmp_path, active=True)] == [(2, True), (0, False)]
    on_trunk = Path(repo.workdir)
    (on_trunk / "goals").mkdir()
    (on_trunk / "goals" / "test_land.py").write_text("")
    assert stop(on_trunk, tmp_path) == (0, False)


def fake_tools(tmp_path: Path, origin: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    tools = {
        "uv": "#!/bin/sh\nmkdir -p dist\n",
        "land": f'#!/bin/sh\necho land "$@" >> {calls}\ngit -C {origin} update-ref refs/heads/{TRUNK} refs/heads/$1\n',
        "gh": f'#!/bin/sh\necho gh "$@" >> {calls}\n[ "$2" = view ] && echo https://example.invalid/release\nexit 0\n',
    }
    for name, body in tools.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return bin_dir, calls


@named(RELEASE)
def test_a_release_lands_through_land(tmp_path: Path, acceptance: str) -> None:
    repo = clone(tmp_path)
    here = Path(repo.workdir)
    (here / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{FIXTURE_VERSION}"\n')
    repo.index.add("pyproject.toml")
    repo.index.write()
    start = repo.create_commit("HEAD", SIGNATURE, SIGNATURE, "x", repo.index.write_tree(), [repo.head.target])
    repo.remotes[REMOTE].push([f"refs/heads/{TRUNK}:refs/heads/{TRUNK}"])
    repo.remotes[REMOTE].fetch()
    refuse_trunk = f'#!/bin/sh\nwhile read -r _ _ ref _; do [ "$ref" = refs/heads/{TRUNK} ] && exit 1; done\nexit 0\n'
    (Path(repo.path) / "hooks" / "pre-push").write_text(refuse_trunk)
    (Path(repo.path) / "hooks" / "pre-push").chmod(0o755)
    bin_dir, calls = fake_tools(tmp_path, Path(origin_of(repo).path))
    identity = {f"GIT_{role}_{part}": "t" for role in ("AUTHOR", "COMMITTER") for part in ("NAME", "EMAIL")}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "release.py")],
        cwd=here,
        env={**os.environ, **identity, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    origin = origin_of(repo)
    trunk = origin.branches.local[TRUNK].peel(Commit)
    assert trunk.parents[0].id == start
    assert origin.references[f"refs/tags/v{RELEASED_VERSION}"].peel(Commit).id == trunk.id
    released = tomllib.loads(trunk.tree["pyproject.toml"].peel(Blob).data.decode())["project"]
    assert released["version"] == RELEASED_VERSION
    assert [name for name in origin.branches.local if name.startswith("release/")] == []
    assert [name for name in repo.branches.local if name.startswith("release/")] == []
    assert [line.split()[:4] for line in calls.read_text().splitlines()][:2] == [
        ["land", f"release/v{RELEASED_VERSION}"],
        ["gh", "release", "create", f"v{RELEASED_VERSION}"],
    ]


@named(ZERO_INTERRUPTS)
def test_no_action_the_goal_or_the_test_names_is_denied(tmp_path: Path, acceptance: str) -> None:
    goal = next(line for line in (ROOT / "goals" / "land.md").read_text().splitlines() if line.startswith("/goal "))
    named_commands = [c.replace("<this session's branch>", BRANCH) for c in GOAL_COMMAND.findall(goal)]
    named_commands = [c.replace("<branch>", BRANCH) for c in named_commands]
    repo = clone(tmp_path)
    tree = work(repo)
    land(repo, push(tree))
    named_commands += observe(repo, BRANCH).cleanup_commands()
    assert len(named_commands) >= 6
    assert [c for c in named_commands if guard_denies(c)] == []
