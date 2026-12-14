import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import setup

ROOT = Path(__file__).resolve().parent.parent.parent
FR = "FR-4"
PINNED = f"{FR}: Every hook stub runs the pinned lefthook through uv, held to uv.lock, whichever checkout installed it."
FAILS_CLOSED = f"{FR}: With `uv` missing from `PATH`, a hook refuses the commit or push instead of passing."
ONLY_LEFTHOOK = (
    f"{FR}: `scripts/setup.py` leaves the hooks directory holding lefthook's stubs and none of git's `.sample` hooks."
)
ACCEPTANCE = (PINNED, FAILS_CLOSED, ONLY_LEFTHOOK)
LEFTHOOK_CONFIG = tomllib.loads((ROOT / "lefthook.toml").read_text(encoding="utf-8"))
CONFIGURED = sorted(name for name, value in LEFTHOOK_CONFIG.items() if isinstance(value, dict))
UV, *LEFTHOOK_ARGS = str(LEFTHOOK_CONFIG["lefthook"]).split()
SYSTEM_PATH = "/usr/bin:/bin"


def named(line: str) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("acceptance", [line], ids=[line])


def test_every_fr_4_acceptance_line_in_product_md_has_a_test() -> None:
    product = (ROOT / "PRODUCT.md").read_text(encoding="utf-8")
    found = re.search(rf"^### {FR}:.*?(?=^#{{1,4}} |\Z)", product, flags=re.MULTILINE | re.DOTALL)
    assert found is not None
    lines = re.findall(r"^  - (.+)$", found.group(0).split("**Acceptance:**", 1)[1], flags=re.MULTILINE)
    assert sorted(f"{FR}: {line}" for line in lines) == sorted(ACCEPTANCE)


def git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def hooked_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(["init", "-q"], repo)
    shutil.copy(ROOT / "lefthook.toml", repo / "lefthook.toml")
    git(["add", "-A"], repo)
    git(["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"], repo)
    return repo


def install_from_deleted_worktree(repo: Path) -> None:
    other = repo.parent / "other"
    git(["worktree", "add", "-q", "--detach", str(other)], repo)
    setup.install_hooks(other)
    shutil.rmtree(other)
    git(["worktree", "prune"], repo)


def fake_uv(tmp_path: Path) -> tuple[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "uv-args"
    (bin_dir / "uv").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {record}\n', encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    return f"{bin_dir}:{SYSTEM_PATH}", record


def run_hook(repo: Path, hook: str, path: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": path}
    stub = repo / ".git" / "hooks" / hook
    return subprocess.run(
        [str(stub), "a", "b"], cwd=repo, env=env, input="", capture_output=True, text=True, check=False
    )


@named(PINNED)
def test_every_stub_runs_the_pinned_lefthook(tmp_path: Path, acceptance: str) -> None:
    repo = hooked_repo(tmp_path)
    install_from_deleted_worktree(repo)
    path, record = fake_uv(tmp_path)
    seen: dict[str, list[str]] = {}
    for hook in CONFIGURED:
        record.unlink(missing_ok=True)
        code = run_hook(repo, hook, path).returncode
        seen[hook] = [str(code), *(record.read_text().split() if record.exists() else [])]
    assert UV == "uv" and LEFTHOOK_ARGS[0] == "run" and LEFTHOOK_ARGS[1] in ("--frozen", "--locked")
    expected = {hook: ["0", *LEFTHOOK_ARGS, "run", hook, "a", "b"] for hook in CONFIGURED}
    assert seen == expected


@named(FAILS_CLOSED)
def test_a_hook_without_uv_refuses(tmp_path: Path, acceptance: str) -> None:
    repo = hooked_repo(tmp_path)
    install_from_deleted_worktree(repo)
    codes = {hook: run_hook(repo, hook, SYSTEM_PATH).returncode for hook in CONFIGURED}
    assert [hook for hook, code in codes.items() if code == 0] == []


@named(ONLY_LEFTHOOK)
def test_setup_leaves_only_lefthook_stubs(tmp_path: Path, acceptance: str) -> None:
    repo = hooked_repo(tmp_path)
    assert list((repo / ".git" / "hooks").glob("*.sample"))
    setup.install_hooks(repo)
    assert sorted(path.name for path in (repo / ".git" / "hooks").iterdir() if path.is_file()) == CONFIGURED
