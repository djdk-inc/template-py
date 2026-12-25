"""Every setup tool answers `--version` with devtools' version and exits 0, through the real CLI."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WANT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
TOOLS = ["preflight", "land", "fanout", "lease", "macjob", "landq", "frsetup", "lifecycle", "remedy"]


@pytest.mark.parametrize("tool", TOOLS)
def test_version(tool: str, tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    done = subprocess.run(
        [sys.executable, "-m", tool, "--version"], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    assert done.stdout.split() == [tool, WANT]
    assert done.stderr == ""


def test_every_console_script_is_covered() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    uncovered = sorted(set(scripts) - set(TOOLS) - {"autonomy", "paved", "policy", "mirror", "frlint", "frgroup"})
    assert uncovered == []
