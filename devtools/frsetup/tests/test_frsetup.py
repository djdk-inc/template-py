"""frsetup fails closed and names every failure. Real git repos and real subprocesses; no network, no model."""

from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import subprocess
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

import frsetup

CONTRACT = """index = "https://us-west1-python.pkg.dev/djdk-inc/python/simple"
signed_off = "DK, 2026-12-22"
outcome_eval = [["true"]]
secrets = []
sign_ins = []
exports = ["export.txt", "missing.txt", "empty.txt"]
devices = [{ name = "off", check = ["false"] }]
commands = ["git status", "git push --force origin x", "git push origin main"]
"""
POLICY = """[land]
when = "green"
ask = false

[decisions]
take = "default"
ask = false

[[decision]]
id = "keep-going"
answer = "answer for keep-going"

[[decision]]
id = "scope-order"
answer = "answer for scope-order"

[[decision]]
id = "cleanup"
answer = "answer for cleanup"

[[decision]]
id = "security-fix"
answer = "answer for security-fix"

[[decision]]
id = "settings-toolchain"
answer = "answer for settings-toolchain"

[[decision]]
id = "scheduled-work"
answer = "answer for scheduled-work"

[[decision]]
id = "fr-bookkeeping"
answer = "answer for fr-bookkeeping"

[[decision]]
id = "design-talk"
answer = "answer for design-talk"

[[denied]]
what = "force push"
command = "git push --force origin x"

[[denied]]
what = "not actually denied"
command = "git tag v1"
"""


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    folder = tmp_path / "PRODUCT" / "FR-7"
    folder.mkdir(parents=True)
    (folder / "FR_7_CONTRACT.toml").write_text(CONTRACT)
    (tmp_path / "run-policy.toml").write_text(POLICY)
    (tmp_path / "AGENTS.md").write_text("Run decisions: run-policy.toml\n")
    (tmp_path / "export.txt").write_text("row")
    (tmp_path / "empty.txt").write_text("")
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    rules = {"allow": ["Bash"], "ask": ["Bash(git push origin main)"], "deny": ["Bash(git push *--force*)"]}
    settings.write_text(json.dumps({"permissions": rules}))
    return tmp_path


def run(repo: Path, name: str) -> list[str]:
    return frsetup.checked(name, repo, frsetup.load(repo, "FR7"))


def test_every_unreadable_export_is_named(repo: Path) -> None:
    assert [p.split(":")[0] for p in run(repo, "exports")] == ["export missing.txt", "export empty.txt"]


def test_a_device_probe_that_exits_nonzero_fails(repo: Path) -> None:
    assert len(run(repo, "devices")) == 1


def test_replay_names_each_command_that_would_prompt_or_be_refused_and_each_policy_drift(repo: Path) -> None:
    assert [p.rsplit(": ", 1)[1] for p in run(repo, "replay")] == [
        "git push --force origin x",
        "git push origin main",
        "git tag v1",
    ]


def test_a_cloud_session_is_not_asked_to_deny_what_the_policy_lists(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_REMOTE", "true")
    settings = repo / ".claude" / "settings.json"
    settings.write_text(json.dumps({"permissions": {"allow": ["Bash"]}}))
    assert run(repo, "replay") == []


def test_replay_without_project_settings_fails(repo: Path) -> None:
    (repo / ".claude" / "settings.json").unlink()
    assert run(repo, "replay")


def test_a_lock_that_takes_a_package_from_another_index_fails(repo: Path) -> None:
    (repo / "uv.lock").write_text('[[package]]\nname = "a"\nsource = { registry = "https://pypi.org/simple" }\n')
    assert frsetup.lock_problems(repo, frsetup.GAR)
    assert frsetup.lock_problems(repo, "https://pypi.org/simple") == []


@pytest.mark.parametrize(
    "broken",
    [
        CONTRACT.replace("secrets = []\n", ""),
        CONTRACT + 'surprise = "x"\n',
        CONTRACT.replace('signed_off = "DK, 2026-12-22"\n', ""),
        CONTRACT.replace('signed_off = "DK, 2026-12-22"', 'signed_off = " "'),
        CONTRACT.replace("https://us-west1-python.pkg.dev/djdk-inc/python/simple", "https://pypi.org/simple"),
    ],
    ids=["missing key", "unknown key", "no sign-off", "empty sign-off", "another index with no reason"],
)
def test_a_contract_that_is_not_exact_is_refused(repo: Path, broken: str) -> None:
    (repo / "PRODUCT" / "FR-7" / "FR_7_CONTRACT.toml").write_text(broken)
    with pytest.raises(frsetup.Refused):
        frsetup.load(repo, "FR7")


def test_a_red_contract_prints_no_goal(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert frsetup.main(["contract", "FR7"]) == 1
    assert "/goal" not in capsys.readouterr().out


@pytest.fixture()
def index(tmp_path: Path) -> Iterator[str]:
    """A one-package simple index on loopback, so a wheel really is downloaded and cached."""
    site = tmp_path / "site"
    wheel = site / "files" / "leaf-1.0-py3-none-any.whl"
    wheel.parent.mkdir(parents=True)
    meta = {
        "leaf/__init__.py": "",
        "leaf-1.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: leaf\nVersion: 1.0\n",
        "leaf-1.0.dist-info/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        "leaf-1.0.dist-info/RECORD": "",
    }
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in meta.items():
            archive.writestr(name, text)
    page = site / "simple" / "leaf" / "index.html"
    page.parent.mkdir(parents=True)
    page.write_text(f'<a href="/files/{wheel.name}">{wheel.name}</a>')
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/simple"
    server.shutdown()


def test_the_prefetch_refills_a_cache_that_lost_a_wheel_the_venv_still_holds(
    tmp_path: Path, index: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "p"\nversion = "1"\nrequires-python = ">=3.12"\ndependencies = ["leaf"]\n'
        f'[[tool.uv.index]]\nurl = "{index}"\ndefault = true\n'
    )
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(frsetup, "inspect_sync", lambda: ["true"])
    subprocess.run(["uv", "sync"], cwd=root, check=True, capture_output=True)
    shutil.rmtree(tmp_path / "cache")
    assert frsetup.prefetch(root) == []
    offline = {**os.environ, "UV_OFFLINE": "1", "UV_PROJECT_ENVIRONMENT": str(tmp_path / "fresh")}
    assert subprocess.run([*frsetup.SYNC], check=False, cwd=root, env=offline, capture_output=True).returncode == 0


def test_the_contract_carries_every_decision_answer_and_refuses_a_missing_one(repo: Path) -> None:
    lines = frsetup.decision_lines(repo)
    assert [line.split(":")[0] for line in lines] == [f"decision {d}" for d in frsetup.DECISIONS]
    policy = repo / "run-policy.toml"
    policy.write_text(policy.read_text().replace('id = "security-fix"', 'id = "other"'))
    with pytest.raises(frsetup.Refused, match="security-fix"):
        frsetup.policy_denied(repo)
