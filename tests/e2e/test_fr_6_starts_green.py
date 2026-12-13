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
