"""land's case set (land/cases.toml), run end to end: a bare remote, a clone wired to this repo's real pre-push,
and a stub check that is red while LAND_CASE_GATE is "red"."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from land import main as land

REPO = Path(__file__).resolve().parents[2]
CASES = cast(list[dict[str, Any]], tomllib.loads((REPO / "land" / "cases.toml").read_text())["case"])
CHECK = '#!/bin/sh\nif [ "${LAND_CASE_GATE:-}" = red ]; then echo "gate is red" >&2; exit 1; fi\n'


def sh(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, check=check, capture_output=True, text=True)


@pytest.fixture
def dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("LAND_CASE_GATE", raising=False)
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    bare, dev = tmp_path / "remote.git", tmp_path / "dev"
    sh(["git", "init", "--bare", "-q", "-b", "main", str(bare)], tmp_path)
    sh(["git", "clone", "-q", str(bare), str(dev)], tmp_path)
    hooks = dev / ".githooks"
    hooks.mkdir()
    shutil.copy(Path(__file__).with_name("pre-push"), hooks / "pre-push")
    (hooks / "install").write_text("#!/bin/sh\n")
    (hooks / "check").write_text(CHECK)
    for hook in hooks.iterdir():
        hook.chmod(0o755)
    sh(["git", "add", "-A"], dev)
    sh(["git", "commit", "-qm", "seed"], dev)
    sh(["git", "push", "-q", "origin", "HEAD:main"], dev)  # the remote's first main, before the clone has a gate
    sh(["git", "remote", "set-head", "origin", "main"], dev)
    sh(["git", "config", "core.hooksPath", ".githooks"], dev)
    monkeypatch.chdir(dev)
    return dev


def main_sha(dev: Path) -> str:
    return sh(["git", "ls-remote", "origin", "refs/heads/main"], dev).stdout.split()[0]


@pytest.mark.parametrize("case", CASES, ids=[str(c["name"]) for c in CASES])
def test_case(
    case: dict[str, Any], dev: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given = cast(dict[str, Any], case["input"])
    files = cast(dict[str, str], given["files"])
    before = main_sha(dev)
    sh(["git", "switch", "-q", "-c", "feat", "origin/main"], dev)
    for name, body in files.items():
        (dev / name).write_text(body)
    sh(["git", "add", "-A"], dev)
    sh(["git", "commit", "-qm", "feat"], dev)

    if given["via"] == "push":
        result = sh(["git", "push", "origin", "HEAD:main"], dev, check=False)
        ok, said = result.returncode == 0, result.stderr
    else:
        if given.get("pushed", True):
            sh(["git", "push", "-q", "-u", "origin", "feat"], dev)
        if not given.get("record", True):
            shutil.rmtree(dev / ".git" / "land" / "gate")
        monkeypatch.setenv("LAND_CASE_GATE", str(given.get("gate", "green")))
        ok = land(["feat"]) == 0
        captured = capfd.readouterr()
        said = captured.out + captured.err

    if case["expect"] == "pass":
        assert ok, said
        sh(["git", "fetch", "-q", "origin"], dev)
        assert main_sha(dev) != before
        assert sh(["git", "diff", "--quiet", "origin/main", "feat", "--", *files], dev, check=False).returncode == 0
    else:
        assert not ok and main_sha(dev) == before, said
        assert case["reason"] in said, said
