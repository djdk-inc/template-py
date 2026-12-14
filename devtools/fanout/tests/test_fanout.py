"""fanout's case set (fanout/cases.toml) and its start path, on temp repos: no network, no session launched."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from fanout import run
from fanout.hooks import run as hook
from fanout.plan import globs_overlap, matches, select
from fanout.product import parse
from fanout.repo import Failed
from fanout.start import DEFAULT_LAUNCH

HERE = Path(__file__).resolve().parent
CASES = tomllib.loads((HERE.parent / "cases.toml").read_text())
CHECKER = HERE.parents[1] / "checker" / "goal_check.py"


def sh(args: list[str], cwd: Path) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class World:
    """A bare origin and a clone whose main holds the given PRODUCT.md, budgets.toml and files."""

    def __init__(self, root: Path, product: str | None, sessions: int | None, files: dict[str, str] | None = None):
        self.root = root
        self.bare = root / "remote.git"
        self.dev = root / "app"
        sh(["git", "init", "--bare", "-q", "-b", "main", str(self.bare)], root)
        sh(["git", "clone", "-q", str(self.bare), str(self.dev)], root)
        seed = {"README.md": "app\n", **(files or {})}
        if product is not None:
            seed["PRODUCT.md"] = product
        if sessions is not None:
            seed["budgets.toml"] = f"[fanout]\nsessions = {sessions}\n"
        for name, body in seed.items():
            (self.dev / name).parent.mkdir(parents=True, exist_ok=True)
            (self.dev / name).write_text(body)
        sh(["git", "add", "-A"], self.dev)
        sh(["git", "commit", "-qm", "seed"], self.dev)
        sh(["git", "push", "-q", "origin", "HEAD:main"], self.dev)
        sh(["git", "remote", "set-head", "origin", "main"], self.dev)

    def branches(self) -> list[str]:
        return sh(["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"], self.dev).split()


@pytest.fixture(autouse=True)
def isolated_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("FANOUT_LAUNCH", raising=False)
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)


def cases(check: str) -> list[Any]:
    return [pytest.param(case, id=case["name"]) for case in CASES["case"] if case["input"]["check"] == check]


def says(case: dict[str, Any]) -> list[str]:
    return str(case.get("reason", "")).split(" | ") if case.get("reason") else []


# --- the case set -------------------------------------------------------------------------------------------


def test_the_case_set_covers_each_check_and_expects_denials() -> None:
    for check in ("select", "stop", "guard"):
        expects = {c.values[0]["expect"] for c in cases(check)}
        assert expects == {"pass", "deny"}, f"{check}: directive 27 wants a denial case, and a pass shows the line"
    for case in CASES["case"]:
        if case["input"]["check"] == "select":
            assert (case["expect"] == "deny") == bool(case["held"]), case["name"]


@pytest.mark.parametrize("case", cases("select"))
def test_selection(case: dict[str, Any]) -> None:
    given = case["input"]
    plan = select(parse(given["product"]), given.get("branches", []), given.get("sessions"))
    assert [fr.id for fr in plan.ready] == case["ready"]
    held = dict(plan.held)
    for fid, phrase in case["held"].items():
        assert fid in held, f"{fid} not held: {plan.lines()}"
        assert phrase in held[fid], held[fid]
    assert set(held) == set(case["held"]), plan.lines()


@pytest.mark.parametrize("case", cases("stop"))
def test_stop_hook_replay(case: dict[str, Any], tmp_path: Path) -> None:
    given = case["input"]
    world = World(tmp_path, given.get("product"), given.get("sessions"))
    if given.get("branch"):
        sh(["git", "switch", "-q", "-c", given["branch"]], world.dev)
    out = io.StringIO()
    assert hook("stop", json.dumps({"cwd": str(world.dev), "stop_hook_active": False}), out) == 0
    decision: dict[str, Any] = json.loads(out.getvalue()) if out.getvalue() else {}
    assert ("deny" if decision.get("decision") == "block" else "pass") == case["expect"]
    for phrase in says(case):
        assert phrase in decision["reason"]


def test_stop_hook_already_continued_passes(tmp_path: Path) -> None:
    case = next(c.values[0] for c in cases("stop") if c.values[0]["expect"] == "deny")
    world = World(tmp_path, case["input"]["product"], case["input"]["sessions"])
    out = io.StringIO()
    hook("stop", json.dumps({"cwd": str(world.dev), "stop_hook_active": True}), out)
    assert out.getvalue() == ""


@pytest.mark.parametrize("case", cases("guard"))
def test_guard(case: dict[str, Any], tmp_path: Path) -> None:
    world = World(tmp_path, CASES["guard_product"], 4)
    given = case["input"]
    branch = given.get("branch") or f"work/fr-{given['fr']:03d}-x"
    tree = tmp_path / "tree"
    sh(["git", "worktree", "add", "-q", "-b", branch, str(tree), "origin/main"], world.dev)
    target = tree / given["path"]
    out = io.StringIO()
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": "x"}, "cwd": str(tree)}
    assert hook("guard", json.dumps(payload), out) == 0
    decision: dict[str, Any] = json.loads(out.getvalue())["hookSpecificOutput"] if out.getvalue() else {}
    assert ("deny" if decision.get("permissionDecision") == "deny" else "pass") == case["expect"]
    for phrase in says(case):
        assert phrase in decision["permissionDecisionReason"]


def wired_guard() -> str:
    settings = json.loads((HERE.parents[1] / ".claude" / "settings.json").read_text())
    groups = settings["hooks"]["PreToolUse"]
    found = [h["command"] for g in groups for h in g["hooks"] if h["command"].endswith("fanout hook guard")]
    assert len(found) == 1, "no single PreToolUse hook runs `fanout hook guard`"
    return found[0]


def bare_env(project_dir: Path) -> dict[str, str]:
    """The hook's own environment: no test venv on PATH, so `fanout` resolves only through the repo it finds."""
    uv = shutil.which("uv")
    assert uv, "uv is not on PATH"
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    return env | {"PATH": f"{Path(uv).parent}:/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(project_dir)}


@pytest.mark.parametrize("case", cases("guard"))
def test_the_wired_guard_decides_from_the_repo_when_the_project_dir_is_elsewhere(
    case: dict[str, Any], tmp_path: Path
) -> None:
    """A session started in a scratch folder and moved into this repo keeps CLAUDE_PROJECT_DIR on the scratch folder."""
    world = World(tmp_path, CASES["guard_product"], 4)
    given = case["input"]
    branch = given.get("branch") or f"work/fr-{given['fr']:03d}-x"
    tree = tmp_path / "tree"
    sh(["git", "worktree", "add", "-q", "-b", branch, str(tree), "origin/main"], world.dev)
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(tree / given["path"]), "content": "x"},
        "cwd": str(tree),
    }
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = subprocess.run(
        ["/bin/sh", "-c", wired_guard()],
        input=json.dumps(payload),
        cwd=HERE.parent,
        env=bare_env(scratch),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    decision: dict[str, Any] = json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else {}
    assert ("deny" if decision.get("permissionDecision") == "deny" else "pass") == case["expect"]


def test_guard_ignores_files_outside_any_repo(tmp_path: Path) -> None:
    out = io.StringIO()
    hook("guard", json.dumps({"tool_input": {"file_path": str(tmp_path / "loose.txt")}}), out)
    assert out.getvalue() == ""


def test_overlap_is_symmetric_on_literal_prefixes() -> None:
    assert globs_overlap("src/a/**", "src/a/b.py") and globs_overlap("src/a/b.py", "src/a/**")
    assert not globs_overlap("src/a/**", "src/b/**")
    assert globs_overlap("src/a", "src/ab/**"), "prefix, not path segment: conservative"
    assert globs_overlap("/abs/**", "x") and globs_overlap("!x", "y") and globs_overlap("", "y")


def test_touches_globs_match_paths() -> None:
    assert matches("src/**", "src/a/b.py") and matches("src/**/*.py", "src/b.py")
    assert matches("tests/", "tests/x/y.py") and matches("README.md", "README.md")
    assert matches("src/*.{py,toml}", "src/a.toml") and not matches("src/*.py", "src/a/b.py")
    assert not matches("../x/**", "x/a") and not matches("README.md", "README.md.bak")


# --- starting ---------------------------------------------------------------------------------------------------

PRODUCT = """# App

### FR-001: Search box
- **Outcome:** a user finds an item by name
- **Acceptance:**
  - typing a name lists matching items
  - an empty result says "No matches"
- **Depends:** none
- **Touches:** `src/search/**`
- **Status:** proposed

### FR-002: Ranking
- **Outcome:** best match first
- **Acceptance:** exact matches rank first
- **Depends:** none
- **Touches:** `src/rank/**`
- **Status:** proposed

### FR-003: Search tweaks
- **Acceptance:** b
- **Depends:** none
- **Touches:** `src/search/tweak.py`
- **Status:** proposed
"""


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path, Path]] = []

    def __call__(self, argv: list[str], cwd: Path, log: Path) -> int:
        self.calls.append((argv, cwd, log))
        return 4242


def checker_files() -> dict[str, str]:
    return {"checker/goal_check.py": CHECKER.read_text()}


def test_dry_run_prints_the_plan_and_starts_nothing(tmp_path: Path) -> None:
    world = World(tmp_path, PRODUCT, 2, checker_files())
    out, launch = io.StringIO(), Recorder()
    assert run(world.dev, dry_run=True, out=out, launcher=launch) == 0
    text = out.getvalue()
    assert "3 proposed, 2 ready, 1 held" in text
    assert "ready FR-001: work/fr-001-search-box" in text and "held FR-003: Touches: overlap ready FR-001" in text
    assert launch.calls == [] and world.branches() == ["main"]


def test_each_ready_fr_gets_a_branch_worktree_frozen_goal_and_one_session(tmp_path: Path) -> None:
    world = World(tmp_path, PRODUCT, 2, checker_files())
    out, launch = io.StringIO(), Recorder()
    assert run(world.dev, dry_run=False, out=out, launcher=launch) == 0, out.getvalue()
    assert sorted(world.branches()) == ["main", "work/fr-001-search-box", "work/fr-002-ranking"]
    assert [cwd.name for _, cwd, _ in launch.calls] == ["fr-001-search-box", "fr-002-ranking"]

    argv, tree, log = launch.calls[0]
    assert tree == tmp_path / "app-worktrees" / "fr-001-search-box"
    assert sh(["git", "branch", "--show-current"], tree) == "work/fr-001-search-box"
    assert sh(["git", "status", "--porcelain"], tree) == ""
    spec = tomllib.loads((tree / "goals/fr-001.toml").read_text())
    assert [c["rubric"] for c in spec["check"]] == [
        "typing a name lists matching items",
        'an empty result says "No matches"',
    ]
    assert {c["kind"] for c in spec["check"]} == {"judge"} and spec["goal"]["outcomes"] == ["FR-001"]
    digest = sh([sys.executable, "checker/goal_check.py", "digest", "goals/fr-001.toml"], tree)
    assert argv[:4] == ["claude", "-p", "--permission-mode", "auto"]
    prompt = argv[-1]
    assert f"--expect {digest}" in prompt and "land --auto" in prompt and "src/search/**" in prompt
    assert log.parent == world.dev / ".git" / "fanout"
    record = json.loads((log.parent / "fr-001.json").read_text())
    assert record["digest"] == digest and record["pid"] == 4242 and record["command"] == argv[:-1]

    again, launch2 = io.StringIO(), Recorder()
    assert run(world.dev, dry_run=False, out=again, launcher=launch2) == 0
    assert launch2.calls == [], "in-flight FRs are not restarted, and FR-003 still overlaps FR-001 in flight"
    assert "held FR-003: Touches: overlap in-flight work/fr-001-search-box" in again.getvalue()
    stop = io.StringIO()
    hook("stop", json.dumps({"cwd": str(world.dev)}), stop)
    assert stop.getvalue() == "", "started FRs empty the ready set"


def test_the_launch_command_is_one_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "{prompt}" in DEFAULT_LAUNCH and DEFAULT_LAUNCH.startswith("claude -p")
    world = World(tmp_path, PRODUCT, 1, checker_files())
    monkeypatch.setenv("FANOUT_LAUNCH", "my-launcher --name {fr} --dir {worktree} {prompt}")
    launch = Recorder()
    run(world.dev, dry_run=False, out=io.StringIO(), launcher=launch)
    argv, tree, _ = launch.calls[0]
    assert argv[:5] == ["my-launcher", "--name", "FR-001", "--dir", str(tree)]


def test_no_checker_on_main_starts_nothing(tmp_path: Path) -> None:
    world = World(tmp_path, PRODUCT, 2)
    out, launch = io.StringIO(), Recorder()
    assert run(world.dev, dry_run=False, out=out, launcher=launch) == 1
    assert "not started FR-001: no checker/goal_check.py on main" in out.getvalue()
    assert launch.calls == [] and world.branches() == ["main"]


def test_a_failed_launch_leaves_no_branch_or_worktree(tmp_path: Path) -> None:
    world = World(tmp_path, PRODUCT, 1, checker_files())

    def broken(argv: list[str], cwd: Path, log: Path) -> int:
        raise Failed("launcher unavailable")

    out = io.StringIO()
    assert run(world.dev, dry_run=False, out=out, launcher=broken) == 1
    assert "not started FR-001: launcher unavailable" in out.getvalue()
    assert world.branches() == ["main"] and not (tmp_path / "app-worktrees" / "fr-001-search-box").exists()


def test_the_cli_runs_as_a_module(tmp_path: Path) -> None:
    world = World(tmp_path, PRODUCT, 2, checker_files())
    shutil.rmtree(world.dev / "checker")
    result = subprocess.run(
        [sys.executable, "-m", "fanout", "--dry-run"],
        cwd=world.dev,
        capture_output=True,
        text=True,
        check=False,
        env={**__import__("os").environ, "PYTHONPATH": str(HERE.parents[1])},
    )
    assert result.returncode == 0 and "2 ready" in result.stdout
