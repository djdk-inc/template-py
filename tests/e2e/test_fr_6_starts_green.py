import json
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[2]
FR = "FR-6"
RED = "preflight FAIL git-history djdk-inc/x: this clone is shallow; run git fetch --unshallow origin"


def copy_with_state(tmp_path: Path, state: str | None) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts" / "hooks").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "hooks" / "guard.py", repo / "scripts" / "hooks" / "guard.py")
    shutil.copy(ROOT / "enforcement.toml", repo / "enforcement.toml")
    subprocess.run(["git", "init", "-q", "-b", "work", str(repo)], check=True)
    if state is not None:
        (repo / ".git" / "preflight").mkdir()
        (repo / ".git" / "preflight" / "state.json").write_text(state)
    return repo


def guard(repo: Path, event: dict[str, object]) -> str | None:
    done = subprocess.run(
        ["python3", str(repo / "scripts" / "hooks" / "guard.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        check=False,
        cwd=repo,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if done.stdout.strip() else None


def test_fr_6_preflight_toml_sets_the_floors_the_gate_needs() -> None:
    tools = tomllib.loads((ROOT / "preflight.toml").read_text(encoding="utf-8"))["tools"]
    assert {"uv", "git", "gh"} <= set(tools)
    assert tuple(int(p) for p in tools["git"].split(".")) >= (2, 45)


@pytest.mark.parametrize(
    ("state", "event", "denied"),
    [
        ("red", {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}, True),
        ("red", {"tool_name": "Bash", "tool_input": {"command": "git -C . push origin work"}}, True),
        ("red", {"tool_name": "Edit", "tool_input": {"file_path": "REPO/src/app.py"}}, True),
        ("red", {"tool_name": "Write", "tool_input": {"file_path": "/tmp/notes.md"}}, False),
        ("red", {"tool_name": "Bash", "tool_input": {"command": "git fetch --unshallow origin"}}, False),
        ("red", {"tool_name": "Read", "tool_input": {"file_path": "REPO/src/app.py"}}, False),
        ("green", {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}, False),
        (None, {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}, False),
    ],
)
def test_fr_6_a_red_preflight_blocks_repo_writes_only(
    tmp_path: Path, state: str | None, event: dict[str, object], denied: bool
) -> None:
    recorded = {"red": json.dumps({"pass": False, "red": [RED]}), "green": json.dumps({"pass": True, "red": []})}
    repo = copy_with_state(tmp_path, recorded.get(state or ""))
    raw = cast(dict[str, object], event["tool_input"])
    tool_input = {k: str(v).replace("REPO", str(repo)) for k, v in raw.items()}
    reason = guard(repo, {**event, "tool_input": tool_input})
    assert (reason is not None and RED in reason) is denied, reason


DEVELOPMENT_GUARD = ROOT.parent / "development" / "preflight" / "__init__.py"


@pytest.mark.skipif(not DEVELOPMENT_GUARD.is_file(), reason="needs a development checkout beside this repo")
@pytest.mark.parametrize(
    ("command", "denied"),
    [
        ("git commit -m x", True),
        ("cd REPO && git push origin work", True),
        ("echo hi > REPO/notes.txt", True),
        ("sh -c 'git commit -m x'", True),
        ("git status", False),
        ("git fetch --unshallow origin", False),
        ("ls REPO | head", False),
    ],
)
def test_fr_6_a_red_preflight_hands_the_call_to_the_recorded_guard(tmp_path: Path, command: str, denied: bool) -> None:
    repo = copy_with_state(tmp_path, json.dumps({"pass": False, "red": [RED], "blocking": [RED]}))
    shutil.copy(DEVELOPMENT_GUARD, repo / ".git" / "preflight" / "guard.py")
    event: dict[str, object] = {
        "tool_name": "Bash",
        "cwd": str(repo),
        "tool_input": {"command": command.replace("REPO", str(repo))},
    }
    reason = guard(repo, event)
    assert (reason is not None and RED in reason) is denied, reason


def test_fr_6_an_unreadable_state_holds_repo_writes(tmp_path: Path) -> None:
    repo = copy_with_state(tmp_path, "{not json")
    reason = guard(repo, {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}})
    assert reason is not None and "unreadable" in reason


def test_fr_6_a_red_worktree_never_blocks_the_main_checkout(tmp_path: Path) -> None:
    repo = copy_with_state(tmp_path, None)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "seed"], check=True)
    other = tmp_path / "other"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "side", str(other)], check=True)
    git_dir = subprocess.run(
        ["git", "-C", str(other), "rev-parse", "--path-format=absolute", "--git-dir"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    (Path(git_dir) / "preflight").mkdir()
    (Path(git_dir) / "preflight" / "state.json").write_text(json.dumps({"pass": False, "red": [RED]}))
    assert guard(repo, {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}) is None
