"""preflight --guard (FR-10): a red recorded state denies repo writes; read-only work and fixes stay allowed."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from preflight import guard, record

CASES = cast(
    list[dict[str, Any]],
    tomllib.loads((Path(__file__).resolve().parents[1] / "guard_cases.toml").read_text())["case"],
)
RED = "preflight FAIL git-history djdk-inc/x: this clone is shallow; run git fetch --unshallow origin"


DEPS = "preflight FAIL deps uv.lock: uv.lock is out of date with pyproject.toml; run uv lock"


def repo(tmp_path: Path, state: str) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if state == "green":
        record(tmp_path, True, [], [])
    elif state == "red":
        record(tmp_path, False, [RED], [RED])
    elif state == "deps":
        record(tmp_path, False, [DEPS], [])
    elif state == "corrupt":
        record(tmp_path, False, [RED], [RED])
        path = tmp_path / ".git" / "preflight" / "state.json"
        path.write_text(path.read_text()[:15])
    return tmp_path


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_guard_case(case: dict[str, Any], tmp_path: Path) -> None:
    root = repo(tmp_path, case["state"])
    event = {**cast(dict[str, Any], case["event"]), "cwd": str(root)}
    reason = guard(event)
    if case["expect"] == "allow":
        assert reason is None, reason
    else:
        assert reason is not None
        assert RED in reason or case["state"] == "corrupt"
        assert case.get("reason", "") in reason


def test_guard_cli_prints_a_deny_decision(tmp_path: Path) -> None:
    root = repo(tmp_path, "red")
    event = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(root)}
    done = subprocess.run(
        [sys.executable, "-m", "preflight", "--guard"],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).resolve().parents[2],
    )
    assert done.returncode == 0, done.stderr
    decision = json.loads(done.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert RED in decision["permissionDecisionReason"]


def test_a_green_run_clears_a_red_state(tmp_path: Path) -> None:
    root = repo(tmp_path, "red")
    record(root, True, [], [])
    assert guard({"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(root)}) is None
