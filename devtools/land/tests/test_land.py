"""End-to-end: drive `land` against a real bare remote and a real pre-push hook, one temp world per test.

The hook is the gate: it fails when a file named RED exists, or when a name used in any uses*.txt is missing
from defs.txt. That makes a semantic conflict possible: two branches each green alone, red together.
Like the real hook, a green run writes the gate record land --auto reads, for a pushed sha that is the clean HEAD.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import remedy
from land import main as land
from land.auto import CHECKER_SHA256

CHECKER = Path(__file__).resolve().parents[2] / "checker" / "goal_check.py"

HOOK = """#!/bin/sh
set -eu
stdin=$(cat)
if [ -n "${LAND_TEST_STDIN:-}" ]; then printf '%s\\n' "$stdin" >> "$LAND_TEST_STDIN"; fi
if [ -n "${LAND_TEST_RACE:-}" ] && [ -f "$LAND_TEST_RACE" ]; then sh "$LAND_TEST_RACE"; rm -f "$LAND_TEST_RACE"; fi
if [ -e RED ]; then mkdir -p work/gate; echo "RED present" > work/gate/tests.log; echo "RED present" >&2; exit 1; fi
cat uses*.txt | while read -r name; do
  grep -qx "$name" defs.txt || { echo "undefined: $name" >&2; exit 1; }
done
head=$(git rev-parse HEAD)
if [ -z "$(git status --porcelain)" ]; then
  records="$(git rev-parse --git-common-dir)/land/gate"; mkdir -p "$records"
  printf '%s\\n' "$stdin" | while read -r _ sha _ _; do if [ "$sha" = "$head" ]; then : > "$records/$sha"; fi; done
fi
if [ -n "${LAND_TEST_ARTIFACTS:-}" ]; then
  mkdir -p .venv node_modules .build test-results && touch .venv/keep node_modules/keep .build/keep test-results/out
fi
"""


def sh(args: list[str], cwd: Path) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class World:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bare = root / "remote.git"
        self.dev = root / "dev"
        sh(["git", "init", "--bare", "-q", "-b", "main", str(self.bare)], root)
        sh(["git", "clone", "-q", str(self.bare), str(self.dev)], root)
        self.write({"defs.txt": "alpha\n", "uses.txt": "alpha\n", ".githooks/pre-push": HOOK})
        (self.dev / ".githooks/pre-push").chmod(0o755)
        sh(["git", "config", "core.hooksPath", ".githooks"], self.dev)
        sh(["git", "add", "-A"], self.dev)
        sh(["git", "commit", "-qm", "seed"], self.dev)
        sh(["git", "push", "-q", "origin", "HEAD:main"], self.dev)
        sh(["git", "remote", "set-head", "origin", "main"], self.dev)

    def write(self, files: dict[str, str | None]) -> None:
        for name, body in files.items():
            path = self.dev / name
            if body is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)

    def branch(self, name: str, files: dict[str, str | None], base: str = "origin/main", verify: bool = False) -> str:
        sh(["git", "fetch", "-q", "origin"], self.dev)
        sh(["git", "switch", "-q", "-c", name, base], self.dev)
        self.write(files)
        sh(["git", "add", "-A"], self.dev)
        sh(["git", "commit", "-qm", name], self.dev)
        sh(["git", "push", "-q", *([] if verify else ["--no-verify"]), "-u", "origin", name], self.dev)
        sha = sh(["git", "rev-parse", "HEAD"], self.dev)
        sh(["git", "switch", "-q", "--detach", "origin/main"], self.dev)
        return sha

    def push_to_main_elsewhere(self, name: str) -> None:
        other = self.root / f"other-{name}"
        sh(["git", "clone", "-q", str(self.bare), str(other)], self.root)
        (other / name).write_text(name)
        sh(["git", "add", "-A"], other)
        sh(["git", "commit", "-qm", name], other)
        sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], other)

    def remote(self, ref: str) -> str:
        out = sh(["git", "ls-remote", str(self.bare), f"refs/heads/{ref}"], self.root).split()
        return out[0] if out else ""

    def main_files(self) -> dict[str, str]:
        listing = sh(["git", "--git-dir", str(self.bare), "ls-tree", "--name-only", "main"], self.root).split()
        return {
            name: sh(["git", "--git-dir", str(self.bare), "show", f"main:{name}"], self.root)
            for name in listing
            if name != ".githooks"
        }


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    world = World(tmp_path)
    monkeypatch.chdir(world.dev)
    return world


def test_green_branch_lands_rebased_and_its_pr_branch_moves_to_the_landed_commit(world: World) -> None:
    original = world.branch("feat", {"defs.txt": "alpha\nbeta\n", "uses.txt": "alpha\nbeta\n"})
    world.push_to_main_elsewhere("moved.txt")

    assert land(["--keep", "feat"]) == 0

    landed = world.remote("main")
    assert world.remote("feat") == landed  # GitHub marks the PR merged: its head is on main
    assert landed != original  # rebased onto the main that moved
    files = world.main_files()
    assert files["defs.txt"] == "alpha\nbeta" and "moved.txt" in files


def test_branch_already_on_main_fast_forwards_and_keeps_its_commit(world: World) -> None:
    original = world.branch("feat", {"defs.txt": "alpha\nbeta\n", "uses.txt": "alpha\nbeta\n"})

    assert land(["--keep", "feat"]) == 0

    assert world.remote("main") == original  # same SHA: GitHub sees main take in the PR head
    assert world.remote("feat") == original
    assert sh(["git", "branch", "--list", "feat"], world.dev) != ""


def test_a_landing_deletes_the_branch_locally_and_on_the_remote_and_its_clean_worktree(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"}, verify=False)

    assert land(["feat"]) == 0

    assert "feat.txt" in world.main_files()
    assert world.remote("feat") == ""
    assert sh(["git", "branch", "--list", "feat"], world.dev) == ""
    assert not tree.exists()


def test_a_dirty_worktree_is_kept_with_its_branch_and_says_so(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"}, verify=False)
    (tree / "notes.txt").write_text("not committed")

    assert land(["feat"]) == 0

    assert (tree / "notes.txt").read_text() == "not committed"
    assert sh(["git", "branch", "--list", "feat"], world.dev) != ""
    assert "kept dirty worktree" in capsys.readouterr().out


def test_the_worktree_land_runs_from_is_kept(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"}, verify=False)
    monkeypatch.chdir(tree)

    assert land(["feat"]) == 0

    assert tree.exists()
    assert sh(["git", "branch", "--list", "feat"], world.dev) != ""


def test_a_refused_remote_delete_is_a_warning_and_the_landing_stands(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    hook = world.bare / "hooks" / "update"
    hook.write_text(
        '#!/bin/sh\n[ "$3" = "0000000000000000000000000000000000000000" ] && { echo "403 forbidden" >&2; exit 1; }\nexit 0\n'
    )
    hook.chmod(0o755)
    world.branch("feat", {"feat.txt": "f\n"})

    assert land(["feat"]) == 0

    assert "feat.txt" in world.main_files()
    assert world.remote("feat") != ""
    assert sh(["git", "branch", "--list", "feat"], world.dev) == ""
    assert "warning: kept origin/feat" in capsys.readouterr().out


def test_red_branch_never_reaches_main(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    before = world.remote("main")
    world.branch("bad", {"RED": "x"})

    assert land(["bad"]) == 1

    assert world.remote("main") == before
    assert "ejected bad: gate red" in capsys.readouterr().out


def test_a_red_gate_keeps_its_logs_past_the_next_landing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    sha = world.branch("bad", {"RED": "x"})

    assert land(["bad"]) == 1

    kept = Path(sh(["git", "rev-parse", "--git-common-dir"], world.dev)).resolve() / "land" / "red" / sha[:12]
    assert (kept / "tests.log").read_text() == "RED present\n"
    assert f"red gate logs kept in {kept}" in capsys.readouterr().out
    world.branch("good", {"defs.txt": "alpha\nbeta\n"})
    assert land(["good"]) == 0
    assert (kept / "tests.log").is_file()


def test_textual_conflict_ejects_that_branch_and_lands_the_rest(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.branch("a", {"defs.txt": "alpha\ngamma\n"})
    world.branch("b", {"defs.txt": "alpha\ndelta\n"})

    assert land(["a", "b"]) == 2

    assert world.main_files()["defs.txt"] == "alpha\ngamma"
    out = capsys.readouterr().out
    assert "ejected b: conflicts with main + batch in defs.txt" in out
    assert "rebase it onto origin/main under a new branch name" in out


def test_union_history_appends_from_two_branches_both_land(world: World) -> None:
    world.branch("history", {".gitattributes": "HISTORY.md merge=union\n", "HISTORY.md": "# History\n"})
    assert land(["history"]) == 0
    world.branch("a", {"HISTORY.md": "# History\n\n## a\n\n- Why a.\n"})
    world.branch("b", {"HISTORY.md": "# History\n\n## b\n\n- Why b.\n"})

    assert land(["a", "b"]) == 0

    history = world.main_files()["HISTORY.md"]
    assert "## a" in history and "## b" in history and "<<<<<<<" not in history


def test_semantic_conflict_bisects_ejects_the_breaking_branch_and_lands_the_rest(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.branch("a", {"defs.txt": "omega\n", "uses.txt": "omega\n"})  # renames alpha
    world.branch("b", {"uses-b.txt": "alpha\n"})  # green alone, red after a
    world.branch("c", {"c.txt": "c\n"})

    assert land(["a", "b", "c"]) == 2

    files = world.main_files()
    assert files["defs.txt"] == "omega" and "c.txt" in files and "uses-b.txt" not in files
    out = capsys.readouterr().out
    assert "ejected b: gate red on main + batch through this branch" in out
    assert "ejected a" not in out and "ejected c" not in out


def test_main_moving_mid_landing_refuses_the_push_then_lands_on_the_new_main(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.branch("feat", {"feat.txt": "f\n"})
    race = world.root / "race.sh"
    race.write_text(
        "unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX\n"
        f"git clone -q {world.bare} {world.root}/racer\n"
        f"cd {world.root}/racer && echo r > race.txt && git add -A && git commit -qm race"
        " && git push -q --no-verify origin HEAD:main\n"
    )
    monkeypatch.setenv("LAND_TEST_RACE", str(race))

    assert land(["feat"]) == 0

    files = world.main_files()
    assert "race.txt" in files and "feat.txt" in files
    assert "push refused" in capsys.readouterr().out


def test_fast_forward_branch_with_a_push_gate_record_lands_without_running_the_hook_again(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pushed = world.branch("feat", {"feat.txt": "f\n"}, verify=True)
    ran = world.root / "stdin.txt"
    monkeypatch.setenv("LAND_TEST_STDIN", str(ran))

    assert land(["feat"]) == 0

    assert not ran.exists()
    assert world.remote("main") == pushed
    assert f"gate already green on {pushed[:10]}" in capsys.readouterr().out


def test_fast_forward_branch_without_a_gate_record_runs_the_hook(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed = world.branch("feat", {"feat.txt": "f\n"})
    ran = world.root / "stdin.txt"
    monkeypatch.setenv("LAND_TEST_STDIN", str(ran))

    assert land(["feat"]) == 0

    assert ran.read_text().split()[1] == pushed
    assert world.remote("main") == pushed


def test_branch_cherry_picked_onto_a_moved_main_runs_the_hook_despite_its_original_record(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = world.branch("feat", {"feat.txt": "f\n"}, verify=True)
    world.push_to_main_elsewhere("moved.txt")
    ran = world.root / "stdin.txt"
    monkeypatch.setenv("LAND_TEST_STDIN", str(ran))

    assert land(["feat"]) == 0

    landed = world.remote("main")
    assert landed != original
    assert ran.read_text().split()[1] == landed


def test_hook_sees_mains_ref_and_the_base_it_lands_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    base = world.remote("main")
    world.branch("feat", {"feat.txt": "f\n"})
    record = world.root / "stdin.txt"
    monkeypatch.setenv("LAND_TEST_STDIN", str(record))

    assert land(["feat"]) == 0

    assert record.read_text().split() == ["refs/heads/main", world.remote("main"), "refs/heads/main", base]


def test_no_pre_push_hook_means_nothing_lands(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    before = world.remote("main")
    world.branch("feat", {"feat.txt": "f\n"})
    sh(["git", "config", "--unset", "core.hooksPath"], world.dev)

    assert land(["feat"]) == 1

    assert world.remote("main") == before
    assert "no executable pre-push hook" in capsys.readouterr().out


def test_a_live_landing_holds_the_lock(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.branch("feat", {"feat.txt": "f\n"})
    lock = world.dev / ".git" / "land" / "lock"
    lock.mkdir(parents=True)
    (lock / "pid").write_text(str(os.getpid()))

    assert land(["feat"]) == 1

    assert "another landing" in capsys.readouterr().out


def test_unpushed_local_commits_are_refused(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    before = world.remote("main")
    world.branch("feat", {"feat.txt": "f\n"})
    sh(["git", "switch", "-q", "feat"], world.dev)
    world.write({"more.txt": "m\n"})
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "more"], world.dev)

    assert land(["feat"]) == 1

    assert world.remote("main") == before
    assert "not pushed to origin" in capsys.readouterr().out


def test_a_branch_never_pushed_is_refused(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    before = world.remote("main")
    sh(["git", "switch", "-q", "-c", "local-only", "origin/main"], world.dev)
    world.write({"local.txt": "l\n"})
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "local only"], world.dev)

    assert land(["local-only"]) == 1

    assert world.remote("main") == before
    assert "never pushed to origin" in capsys.readouterr().out


STACKED = """#!/bin/sh
# Test land-stacked hook: number each landing branch's pending note from the stacked tree, like in-flight's FR rows.
[ -f pending.txt ] || exit 0
[ "$(cat pending.txt)" = fail ] && { echo "refusing $1"; exit 3; }
n=$(( $(cat counter.txt 2>/dev/null || echo 0) + 1 ))
echo "$n" > counter.txt
echo "$n $(cat pending.txt)" >> numbered.txt
git rm -q pending.txt
git add counter.txt numbered.txt
git commit -qm "number $1 as $n"
"""


def with_stacked_hook(world: World) -> None:
    sh(["git", "switch", "-q", "-C", "hook", "origin/main"], world.dev)
    world.write({".githooks/land-stacked": STACKED})
    (world.dev / ".githooks/land-stacked").chmod(0o755)
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "land-stacked hook"], world.dev)
    sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], world.dev)
    sh(["git", "switch", "-q", "--detach", "origin/main"], world.dev)


def test_land_stacked_hook_commits_on_each_branch_in_stack_order(world: World) -> None:
    with_stacked_hook(world)
    world.branch("a", {"pending.txt": "from a\n"})
    world.branch("b", {"pending.txt": "from b\n", "b.txt": "b\n"})

    assert land(["--keep", "a", "b"]) == 0

    files = world.main_files()
    assert files["numbered.txt"] == "1 from a\n2 from b"
    assert files["counter.txt"] == "2"
    assert "pending.txt" not in files
    assert world.remote("b") == world.remote("main")


def test_land_stacked_hook_also_runs_on_a_fast_forward_branch(world: World) -> None:
    with_stacked_hook(world)
    pushed = world.branch("ff", {"pending.txt": "ff\n"})

    assert land(["--keep", "ff"]) == 0

    assert world.main_files()["numbered.txt"] == "1 ff"
    assert world.remote("main") != pushed
    assert world.remote("ff") == world.remote("main")


def test_a_failing_land_stacked_hook_ejects_only_that_branch(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    with_stacked_hook(world)
    world.branch("bad", {"pending.txt": "fail\n"})
    world.branch("good", {"good.txt": "g\n"})

    assert land(["bad", "good"]) == 2

    files = world.main_files()
    assert "good.txt" in files and "pending.txt" not in files
    out = capsys.readouterr().out
    assert "refusing bad" in out and "land-stacked hook failed" in out


# --- land --auto ---------------------------------------------------------------

GOAL = """[goal]
name = "feat"
outcome = "feat.txt is on main"

[[check]]
id = "feat"
kind = "test"
run = "test -f {needs}"
"""


def seed_goal(world: World, needs: str = "feat.txt") -> str:
    """Put the frozen checker and a goal spec on main; return the spec's digest."""
    sh(["git", "fetch", "-q", "origin"], world.dev)
    sh(["git", "switch", "-q", "--detach", "origin/main"], world.dev)
    world.write({"checker/goal_check.py": CHECKER.read_text(), "goal.toml": GOAL.format(needs=needs)})
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "goal"], world.dev)
    sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], world.dev)
    return sh([sys.executable, str(CHECKER), "digest", "goal.toml"], world.dev)


def workstream(world: World, name: str, files: dict[str, str | None], verify: bool = True) -> tuple[Path, str]:
    """A pushed branch checked out in its own worktree, as a session holds it."""
    sha = world.branch(name, files, verify=verify)
    tree = world.root / f"ws-{name}"
    sh(["git", "worktree", "add", "-q", str(tree), name], world.dev)
    return tree, sha


def record(tree: Path, digest: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.chdir(tree)
    args = ["--record", "--outcome", "feat.txt is on main", "--goal", "goal.toml", "--expect", digest]
    return land([*args, "--", "cat", "feat.txt"])


def note(world: World, sha: str) -> dict[str, Any]:
    out = sh(["git", "--git-dir", str(world.bare), "notes", "--ref=refs/notes/land", "show", sha], world.root)
    return json.loads(out)


def refused(world: World, before: str, capsys: pytest.CaptureFixture[str], reason: str) -> None:
    assert land(["--auto"]) == 1
    out = capsys.readouterr().out
    assert world.remote("main") == before
    assert out.splitlines()[-1].startswith("NOT LANDED: ") and reason in out


def test_checker_sha256_is_pinned_to_this_repos_checker() -> None:
    assert hashlib.sha256(CHECKER.read_bytes()).hexdigest() == CHECKER_SHA256


def test_auto_lands_a_proven_workstream_then_cleans_up_only_what_is_its_own(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    world.branch("warm", {"warm.txt": "w\n"})
    monkeypatch.setenv("LAND_TEST_ARTIFACTS", "1")  # a gate run in land's scratch tree leaves output and caches
    assert land(["warm"]) == 0
    monkeypatch.delenv("LAND_TEST_ARTIFACTS")
    tree, tip = workstream(world, "feat", {"feat.txt": "f\n"})
    other, _ = workstream(world, "other", {"other.txt": "o\n"})
    (other / "test-results").mkdir()
    (other / "test-results" / "out").write_text("theirs")
    (tree / "test-results").mkdir()
    (tree / "test-results" / "out").write_text("ours")
    assert record(tree, digest, monkeypatch) == 0

    assert land(["--auto"]) == 0

    landed = world.remote("main")
    assert capsys.readouterr().out.splitlines()[-1] == f"LANDED {landed}"
    assert "feat.txt" in world.main_files()
    result = note(world, landed)
    assert result["kind"] == "landing" and result["source"] == tip
    assert str(result["goal"]).startswith("GOAL CHECK: PASS 1/1")
    assert landed == tip  # already on main: fast-forwarded, so the landing note carries the evidence
    evidence = result["evidence"]
    assert evidence["outcome"] == "feat.txt is on main" and evidence["sha"] == tip
    # The workstream is gone: worktree, local branch, remote branch, gate record.
    assert not tree.exists()
    assert world.remote("feat") == ""
    assert sh(["git", "branch", "--list", "feat"], world.dev) == ""
    assert not (world.dev / ".git" / "land" / "gate" / tip).exists()
    # Land's scratch tree keeps dependency and build caches (SwiftPM's .build) and loses everything else untracked.
    scratch = world.dev / ".git" / "land" / "tree"
    assert (scratch / ".venv" / "keep").exists() and (scratch / "node_modules" / "keep").exists()
    assert (scratch / ".build" / "keep").exists()
    assert not (scratch / "test-results").exists()
    # Another workstream is untouched.
    assert (other / "test-results" / "out").read_text() == "theirs"
    assert world.remote("other") != "" and sh(["git", "branch", "--list", "other"], world.dev) != ""


def test_auto_never_deletes_a_dirty_worktree(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"})
    assert record(tree, digest, monkeypatch) == 0
    (tree / "notes.txt").write_text("not committed")
    (tree / "test-results").mkdir()
    (tree / "test-results" / "out").write_text("left as found")

    assert land(["--auto"]) == 0

    assert "feat.txt" in world.main_files()
    assert (tree / "notes.txt").read_text() == "not committed"
    assert (tree / "test-results" / "out").exists()
    assert sh(["git", "branch", "--list", "feat"], world.dev) != ""
    assert "kept dirty worktree" in capsys.readouterr().out


def test_auto_refuses_without_a_gate_record_for_the_pushed_sha(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"}, verify=False)  # pushed past the gate
    assert record(tree, digest, monkeypatch) == 0

    refused(world, world.remote("main"), capsys, "no pre-push gate record")
    assert tree.exists() and world.remote("feat") != ""


def test_auto_refuses_without_evidence(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_goal(world)
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"})
    monkeypatch.chdir(tree)

    refused(world, world.remote("main"), capsys, "no evidence record")


def test_auto_refuses_evidence_taken_on_another_sha(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    tree, tip = workstream(world, "feat", {"feat.txt": "f\n"})
    assert record(tree, digest, monkeypatch) == 0
    stale = note(world, tip) | {"sha": world.remote("main")}
    sh(["git", "notes", "--ref=refs/notes/land", "add", "-f", "-m", json.dumps(stale), tip], tree)

    refused(world, world.remote("main"), capsys, "evidence was taken on")


def test_auto_refuses_a_red_goal_check_on_the_combined_tree(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world, needs="never.txt")
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"})
    assert record(tree, digest, monkeypatch) == 0

    refused(world, world.remote("main"), capsys, "goal check is not a PASS")
    assert tree.exists() and world.remote("feat") != ""


def test_auto_refuses_a_checker_that_is_not_the_frozen_one(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    loosened = CHECKER.read_text() + "\n# loosened\n"
    tree, tip = workstream(world, "feat", {"feat.txt": "f\n", "checker/goal_check.py": loosened})
    assert record(tree, digest, monkeypatch) == 1  # land --record will not vouch for it
    goal = {"spec": "goal.toml", "digest": digest, "checker": "checker/goal_check.py", "checker_sha256": CHECKER_SHA256}
    forged = {
        "kind": "evidence",
        "sha": tip,
        "outcome": "feat.txt is on main",
        "goal": goal,
        "proof": {"command": ["true"], "exit": 0, "output": ""},
    }
    sh(["git", "notes", "--ref=refs/notes/land", "add", "-f", "-m", json.dumps(forged), tip], tree)

    refused(world, world.remote("main"), capsys, "not the frozen checker's")


def test_record_refuses_uncommitted_changes(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = seed_goal(world)
    tree, _ = workstream(world, "feat", {"feat.txt": "f\n"})
    (tree / "feat.txt").write_text("edited")

    assert record(tree, digest, monkeypatch) == 1

    assert "uncommitted changes" in capsys.readouterr().out


PRODUCT = "# Product\n\n| FR | Behaviour |\n|---|---|\n| FR-1 | one |\n| FR-2 | two |\n"


def test_fr_placeholders_get_the_next_numbers_at_landing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.branch("seed", {"PRODUCT.md": PRODUCT})
    assert land(["seed"]) == 0
    rows = PRODUCT + "| FR-NNN | three |\n| FR-NNN | four |\n\nProse citing FR-NNN is not a row.\n"
    world.branch("feature", {"PRODUCT.md": rows})

    assert land(["feature"]) == 0

    product = world.main_files()["PRODUCT.md"]
    assert "| FR-3 | three |" in product and "| FR-4 | four |" in product
    assert "Prose citing FR-NNN is not a row." in product
    assert "allocated FR-3, FR-4 in PRODUCT.md" in capsys.readouterr().out


def test_fr_allocation_keeps_zero_padding(world: World) -> None:
    world.branch("seed", {"PRODUCT.md": "### FR-007: seven\n"})
    assert land(["seed"]) == 0
    world.branch("feature", {"PRODUCT.md": "### FR-007: seven\n### FR-NNN: eight\n"})

    assert land(["feature"]) == 0

    assert world.main_files()["PRODUCT.md"] == "### FR-007: seven\n### FR-008: eight"


def test_no_placeholder_lands_the_branch_head_unchanged(world: World) -> None:
    sha = world.branch("plain", {"PRODUCT.md": PRODUCT})

    assert land(["plain"]) == 0

    assert sh(["git", "--git-dir", str(world.bare), "rev-parse", "main"], world.root) == sha


def test_fr_numbers_once_used_are_never_reused(world: World) -> None:
    world.branch("seed", {"PRODUCT.md": PRODUCT + "| FR-3 | three |\n"})
    assert land(["seed"]) == 0
    world.branch("drop", {"PRODUCT.md": PRODUCT})
    assert land(["drop"]) == 0
    world.branch("feature", {"PRODUCT.md": PRODUCT + "| FR-NNN | four |\n"})

    assert land(["feature"]) == 0

    assert "| FR-4 | four |" in world.main_files()["PRODUCT.md"]


def test_red_only_after_allocation_ejects_the_branch_that_allocated(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.dev / "uses-fr.txt").symlink_to("PRODUCT.md")
    world.branch("numbered", {"PRODUCT.md": "FR-NNN\n", "defs.txt": "alpha\nFR-NNN\n"})
    world.branch("innocent", {"innocent.txt": "fine\n"})

    assert land(["numbered", "innocent"]) == 2

    out = capsys.readouterr().out
    assert "innocent.txt" in world.main_files()
    assert "PRODUCT.md" not in world.main_files()
    assert "numbered" in out and "gate red" in out


def test_every_landing_runs_fanout_after_it(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.branch("feat", {"defs.txt": "alpha\nbeta\n"})

    assert land(["feat"]) == 0

    err = capsys.readouterr().err
    assert "land: fanout: 0 proposed, 0 ready" in err  # directive 29: no PRODUCT.md here, so nothing to start


def test_a_fanout_failure_is_reported_and_the_landing_stands(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import land as land_module

    monkeypatch.setattr(land_module, "FANOUT", [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"])
    landed = world.branch("feat", {"defs.txt": "alpha\nbeta\n"})

    assert land(["feat"]) == 0

    assert world.remote("main") == landed
    captured = capsys.readouterr()
    assert "land: boom" in captured.err and "fanout failed with exit 3 (the landing stands)" in captured.err


def test_nothing_landed_runs_no_fanout(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.branch("bad", {"RED": "x"})

    assert land(["bad"]) == 1

    assert "fanout" not in capsys.readouterr().err


GROUPED = "# App\n\n### FR-1: One\n\n- **Status:** open\n\n### FR-2: Two\n\n- **Status:** open\n"


def test_a_branch_that_builds_two_fr_groups_is_named_and_still_lands(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    sh(["git", "switch", "-q", "--detach", "origin/main"], world.dev)
    world.write({"PRODUCT.md": GROUPED, "pyproject.toml": "[tool.frgroup]\nexempt = []\n"})
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "frgroup on"], world.dev)
    sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], world.dev)
    world.branch("fr1-and-fr2", {"code.py": "both"})

    assert land(["fr1-and-fr2"]) == 0

    out = capsys.readouterr().out
    assert "frgroup fr1-and-fr2:" in out and "landing anyway" in out
    assert "code.py" in world.main_files()


def test_a_landing_publishes_its_gate_record_as_a_branch_commit(world: World) -> None:
    world.branch("feat", {"defs.txt": "alpha\nbeta\n"})

    assert land(["feat"]) == 0

    head = world.remote("main")
    subjects = sh(["git", "--git-dir", str(world.bare), "log", "--format=%s", "land-gate"], world.root).splitlines()
    assert any(line.startswith(f"land gate green: {head} on ") for line in subjects)


LEFTHOOK_SKIPS = """#!/bin/sh
# stand-in that names lefthook: every job skipped, exit 0
cat >/dev/null
echo "  o gate - no matching push files"
exit 0
"""

LEFTHOOK_RECORDS_ARGS = """#!/bin/sh
# stand-in that names lefthook: records the arguments it was run with
cat >/dev/null
echo "$@" >> "$LAND_TEST_ARGS"
"""


def install_hook(world: World, body: str) -> None:
    sh(["git", "switch", "-q", "main"], world.dev)
    world.write({".githooks/pre-push": body})
    (world.dev / ".githooks/pre-push").chmod(0o755)
    sh(["git", "add", "-A"], world.dev)
    sh(["git", "commit", "-qm", "swap the pre-push hook"], world.dev)
    sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], world.dev)


def test_a_gate_that_ran_nothing_is_not_a_pass(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    install_hook(world, LEFTHOOK_SKIPS)
    world.branch("feat", {"feat.txt": "f\n"})
    before = world.remote("main")

    land(["feat"])

    assert world.remote("main") == before
    assert "ran nothing" in capsys.readouterr().out


def test_a_lefthook_hook_is_forced_to_run_in_the_scratch_tree(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    install_hook(world, LEFTHOOK_RECORDS_ARGS)
    world.branch("feat", {"feat.txt": "f\n"})
    args = world.root / "args.txt"
    monkeypatch.setenv("LAND_TEST_ARGS", str(args))

    land(["feat"])

    assert "--force" in args.read_text()


def test_fr_allocation_skips_numbers_that_exist_as_product_directories(world: World) -> None:
    # Trace kind land-allocated-colliding-fr-number: PRODUCT.md listed FR-1..FR-2 but PRODUCT/FR-5/ existed.
    world.branch("seed", {"PRODUCT.md": PRODUCT, "PRODUCT/FR-5/PROJECT.md": "five\n"})
    assert land(["seed"]) == 0
    world.branch("feature", {"PRODUCT.md": PRODUCT + "| FR-NNN | next |\n"})

    assert land(["feature"]) == 0

    assert "| FR-6 | next |" in world.main_files()["PRODUCT.md"]


def test_fr_allocation_skips_numbers_main_gained_while_the_branch_waited(world: World) -> None:
    world.branch("old", {"PRODUCT.md": PRODUCT + "| FR-NNN | next |\n"})
    other = world.root / "other-fr"
    sh(["git", "clone", "-q", str(world.bare), str(other)], world.root)
    (other / "PRODUCT/FR-9").mkdir(parents=True)
    (other / "PRODUCT/FR-9/PROJECT.md").write_text("nine\n")
    sh(["git", "add", "-A"], other)
    sh(["git", "commit", "-qm", "nine"], other)
    sh(["git", "push", "-q", "--no-verify", "origin", "HEAD:main"], other)

    assert land(["old"]) == 0

    assert "| FR-10 | next |" in world.main_files()["PRODUCT.md"]


def test_a_fix_for_a_flagged_package_lands_with_the_branch(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def fix(tree: Path) -> remedy.Outcome:
        (tree / "uv.lock").write_text("fixed\n")
        return remedy.Outcome(fixed=["lib 1 -> 2"])

    monkeypatch.setattr(remedy, "fix", fix)
    world.branch("work/a", {"a.txt": "a\n"})
    assert land(["work/a"]) == 0
    assert world.main_files()["uv.lock"] == "fixed"


def test_an_unresolved_flagged_package_lands_nothing_and_keeps_its_escalation(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fix(tree: Path) -> remedy.Outcome:
        (tree / remedy.ESCALATIONS).write_text("[[escalation]]\n")
        return remedy.Outcome(removed=["tool"], problems=["gate still uses tool"])

    monkeypatch.setattr(remedy, "fix", fix)
    world.branch("work/a", {"a.txt": "a\n"})
    before = world.remote("main")
    assert land(["work/a"]) == 1
    assert world.remote("main") == before
    [kept] = sh(["git", "ls-remote", str(world.bare), "refs/heads/security-escalation-*"], world.root).splitlines()
    assert kept.split()[0] != before
