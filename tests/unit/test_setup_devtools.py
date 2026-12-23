import subprocess
from pathlib import Path

import pytest

from scripts import setup


def stubbed(monkeypatch: pytest.MonkeyPatch, fail: bool) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(command: list[str], check: bool) -> None:
        calls.append(command)
        if fail:
            raise subprocess.CalledProcessError(1, command)

    def no_binaries() -> list[setup.Binary]:
        return []

    def auth(config: Path = Path()) -> str:
        return "auth"

    def hooks(root: Path = Path()) -> str:
        return "hooks"

    monkeypatch.setattr(setup.subprocess, "run", fake_run)
    monkeypatch.setattr(setup, "binaries", no_binaries)
    monkeypatch.setattr(setup, "artifact_registry_auth", auth)
    monkeypatch.setattr(setup, "install_hooks", hooks)
    return calls


def test_a_full_setup_reinstalls_devtools_from_main(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stubbed(monkeypatch, fail=False)
    setup.run(hooks=True)
    assert calls == [["uv", "tool", "install", "--quiet", "--force", "--refresh", setup.DEVTOOLS]]
    assert "@main#" in setup.DEVTOOLS


def test_the_gate_setup_installs_no_devtools(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stubbed(monkeypatch, fail=False)
    setup.run(hooks=False)
    assert calls == []


def test_a_failed_install_fails_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    stubbed(monkeypatch, fail=True)
    with pytest.raises(subprocess.CalledProcessError):
        setup.run(hooks=True)
