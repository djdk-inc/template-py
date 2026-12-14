import json
import os
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FR = "FR-5"
DEVTOOLS = "git+https://github.com/djdk-inc/template-py@31d049c0b593d65a7ad84374750971a1ccf00a09#subdirectory=devtools"
KEYS = {"repos", "deps", "tools", "secret", "gcloud", "identity", "needs"}


def session_start_commands() -> list[str]:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    return [h["command"] for group in settings["hooks"]["SessionStart"] for h in group["hooks"]]


def test_fr_5_session_start_runs_preflight_from_template_py_devtools() -> None:
    found = [c for c in session_start_commands() if c.startswith("s=preflight.toml;")]
    assert len(found) == 1
    assert f"{DEVTOOLS} preflight --hook" in found[0]


def test_fr_5_preflight_toml_holds_only_known_keys() -> None:
    config = tomllib.loads((ROOT / "preflight.toml").read_text(encoding="utf-8"))
    assert set(config) <= KEYS
    assert "djdk-inc/template-py" in config["repos"]


def test_fr_5_unreachable_devtools_prints_one_fail_line(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("#!/bin/sh\necho 'error: Git operation failed' >&2\nexit 2\n")
    (bin_dir / "uv").chmod(0o755)
    command = next(c for c in session_start_commands() if c.startswith("s=preflight.toml;"))
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(ROOT)}
    done = subprocess.run(["/bin/sh", "-c", command], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0
    assert done.stdout.strip().startswith("preflight FAIL git-read djdk-inc/template-py")
