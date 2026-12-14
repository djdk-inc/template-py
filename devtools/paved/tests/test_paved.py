"""paved's case set (paved/cases.toml), run against the fixture repos, then paved on this repo itself."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from paved import main as paved

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
REPO = HERE.parents[1]
CASES = cast(list[dict[str, Any]], tomllib.loads((REPO / "paved" / "cases.toml").read_text())["case"])


@pytest.mark.parametrize("case", CASES, ids=[str(c["input"]) for c in CASES])
def test_case(case: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    code = paved(["--root", str(FIXTURES / case["input"]), "--workspace", str(FIXTURES / "workspace")])
    err = capsys.readouterr().err
    if case["expect"] == "pass":
        assert (code, err) == (0, "")
        return
    assert code == 1
    failures = [line for line in err.splitlines() if not line.startswith("paved: RED")]
    assert len(failures) == 1 and case["reason"] in failures[0], err


def test_case_set_has_a_case_for_every_fixture_and_a_denial() -> None:
    fixtures = {p.name for p in FIXTURES.iterdir() if p.is_dir() and not p.name.startswith(".")} - {"workspace"}
    assert {c["input"] for c in CASES} == fixtures
    assert any(c["expect"] in ("fail", "deny") for c in CASES)


def test_console_script_runs_on_this_repo() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "paved", "--root", str(REPO)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
