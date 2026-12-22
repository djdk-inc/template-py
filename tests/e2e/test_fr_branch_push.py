import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
LEFTHOOK = ROOT / ".venv" / "bin" / "lefthook"
IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
BRANCH = "work/fr-32-push"
POST_COMMIT_SECTION = re.compile(r"^\[post-commit\].*?(?=^\[post-merge\])", flags=re.MULTILINE | re.DOTALL)


def git(cwd: Path, *args: str) -> str:
    ran = subprocess.run(["git", *IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    return ran.stdout.strip()


@pytest.fixture
def clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    config = (ROOT / "lefthook.toml").read_text(encoding="utf-8")
    (work / "lefthook.toml").write_text(POST_COMMIT_SECTION.findall(config)[0], encoding="utf-8")
    (work / "pyproject.toml").write_text("[project]\nname = 'x'\nversion = '0'\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "base")
    git(work, "push", "-q", "origin", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(f'#!/bin/sh\nshift 4\nexec {LEFTHOOK} "$@"\n', encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    subprocess.run([str(LEFTHOOK), "install"], cwd=work, check=True, capture_output=True)
    return origin, work


def commit(work: Path, name: str) -> str:
    (work / f"{name}.txt").write_text(name, encoding="utf-8")
    git(work, "add", f"{name}.txt")
    git(work, "commit", "-q", "-m", name)
    return git(work, "rev-parse", "HEAD")


def remote_ref(origin: Path, ref: str) -> str:
    return git(origin, "rev-parse", "-q", "--verify", ref) if git(origin, "for-each-ref", ref) else ""


def test_every_commit_on_an_fr_branch_is_on_the_remote_at_once(clone: tuple[Path, Path]) -> None:
    origin, work = clone
    git(work, "checkout", "-q", "-b", BRANCH)
    for name in ("a", "b", "c"):
        commit(work, name)
        assert remote_ref(origin, f"refs/heads/{BRANCH}") == git(work, "rev-parse", "HEAD")


def test_a_commit_on_main_is_never_pushed(clone: tuple[Path, Path]) -> None:
    origin, work = clone
    before = remote_ref(origin, "refs/heads/main")
    assert commit(work, "m") != before
    assert remote_ref(origin, "refs/heads/main") == before


def test_a_failed_push_does_not_fail_the_commit_and_the_next_one_carries_it(clone: tuple[Path, Path]) -> None:
    origin, work = clone
    git(work, "checkout", "-q", "-b", BRANCH)
    git(work, "remote", "set-url", "origin", f"{origin}.gone")
    lost = commit(work, "offline")
    assert git(work, "rev-parse", "HEAD") == lost
    git(work, "remote", "set-url", "origin", str(origin))
    sha = commit(work, "online")
    assert remote_ref(origin, f"refs/heads/{BRANCH}") == sha
    git(origin, "merge-base", "--is-ancestor", lost, sha)
