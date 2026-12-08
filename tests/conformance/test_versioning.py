import subprocess
import sys
import tomllib
from pathlib import Path

from scripts.check import diff_failures

ROOT = Path(__file__).resolve().parent.parent.parent


def test_release_refuses_a_major_bump() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/release.py", "--bump", "major", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "named release" in result.stdout + result.stderr


def test_version_is_x_y_z() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert len(str(version).split(".")) == 3


def test_a_docs_or_test_only_change_does_not_bump_the_version(tmp_path: Path) -> None:
    def commit(message: str) -> None:
        subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", *identity, "commit", "-qm", message], cwd=tmp_path, check=True)

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.1.0"\n')
    (tmp_path / "README.md").write_text("x\n")
    commit("base")
    subprocess.run(["git", "branch", "base"], cwd=tmp_path, check=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.1.1"\n')
    commit("release alone")
    assert diff_failures(tmp_path, "base...HEAD") == []
    (tmp_path / "README.md").write_text("y\n")
    commit("docs")
    assert diff_failures(tmp_path, "base...HEAD") == [
        "base...HEAD: a docs- or test-only change bumps the version; it moves only at release"
    ]
