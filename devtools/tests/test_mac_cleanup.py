"""tools/mac-cleanup.sh removes only clean, merged, idle linked worktrees.

It never removes a main checkout, a dirty worktree or a recently touched one,
and a dry run deletes nothing.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "mac-cleanup.sh"
LONG_AGO = time.time() - 10 * 86400


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"},
    )


def age(tree: Path) -> None:
    for path in tree.rglob("*"):
        if ".git" not in path.relative_to(tree).parts and path.is_file():
            os.utime(path, (LONG_AGO, LONG_AGO))


def run(home: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *flags],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "HOME": str(home), "CLAUDE_TMP": str(home / "ct")},
    )


@pytest.fixture
def home(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    main = workspace / "repo"
    git(workspace, "clone", "-q", str(origin), str(main))
    (main / "a.txt").write_text("a")
    git(main, "add", "a.txt")
    git(main, "commit", "-q", "-m", "init")
    git(main, "push", "-q", "origin", "HEAD:main")
    git(main, "fetch", "-q", "origin")
    for name in ("merged-idle", "merged-dirty"):
        git(main, "worktree", "add", "-q", "-b", name, str(workspace / name), "origin/main")
    (workspace / "merged-dirty" / "wip.txt").write_text("uncommitted")
    age(workspace / "merged-idle")
    age(workspace / "merged-dirty")
    return tmp_path


def test_dry_run_deletes_nothing(home: Path) -> None:
    out = run(home).stdout
    assert "merged-idle" in out
    assert (home / "workspace" / "merged-idle").exists()


def test_apply_removes_only_the_clean_idle_linked_worktree(home: Path) -> None:
    run(home, "--apply")
    workspace = home / "workspace"
    assert not (workspace / "merged-idle").exists()
    assert (workspace / "merged-dirty" / "wip.txt").exists()
    assert (workspace / "repo" / "a.txt").exists()


def test_main_checkout_is_never_listed(home: Path) -> None:
    out = run(home).stdout
    assert str(home / "workspace" / "repo") + "\n" not in out


def test_apply_deletes_merged_branch_but_keeps_checked_out_ones(home: Path) -> None:
    main = home / "workspace" / "repo"
    git(main, "branch", "merged-spare", "origin/main")
    run(home, "--apply")
    branches = subprocess.run(
        ["git", "branch", "--format=%(refname:short)"], cwd=main, capture_output=True, text=True, check=True
    ).stdout.split()
    assert "merged-spare" not in branches
    assert "merged-dirty" in branches
