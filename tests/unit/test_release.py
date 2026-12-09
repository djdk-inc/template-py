import shutil
import subprocess
import tomllib
from pathlib import Path

from scripts import release

ROOT = Path(__file__).resolve().parent.parent.parent


def test_a_version_bump_leaves_a_lock_that_uv_sync_locked_accepts(tmp_path: Path) -> None:
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy(ROOT / name, tmp_path / name)
    release.bump(tmp_path, "9.9.9")
    check = subprocess.run(["uv", "lock", "--check", "--offline"], cwd=tmp_path, capture_output=True, check=False)
    project = tomllib.loads((tmp_path / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    locked = tomllib.loads((tmp_path / "uv.lock").read_text(encoding="utf-8"))["package"]
    assert (check.returncode, project["version"]) == (0, "9.9.9")
    assert [package["version"] for package in locked if package["name"] == project["name"]] == ["9.9.9"]
