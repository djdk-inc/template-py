import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import repo_settings

FAKE_GH = """import json, os, sys
from pathlib import Path

state = Path(os.environ["FAKE_GH_STATE"])
data = json.loads(state.read_text())
args = sys.argv[2:]
if args[0] != "-X":
    print(json.dumps(data["repos"].get(args[0], {})))
    raise SystemExit(0)
data["writes"] += 1
current = data["repos"].setdefault(args[2], {})
for flag, pair in zip(args[3::2], args[4::2]):
    key, value = pair.split("=", 1)
    if key not in data["ignored"]:
        current[key] = {"true": True, "false": False}[value] if flag == "-F" else value
state.write_text(json.dumps(data))
"""
REPO = "repos/djdk-inc/new-thing"


def project(tmp_path: Path, origin: str) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "remote", "add", "origin", origin], cwd=root, check=True)
    return root


def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignored: list[str]) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
    gh.chmod(0o755)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"repos": {}, "writes": 0, "ignored": ignored}))
    monkeypatch.setenv("FAKE_GH_STATE", str(state))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return state


def test_a_new_repo_gets_every_standard_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = fake_gh(tmp_path, monkeypatch, [])
    repo_settings.apply(project(tmp_path, "git@github.com:djdk-inc/new-thing.git"))
    repos = json.loads(state.read_text())["repos"]
    assert repos == {REPO: repo_settings.REPOSITORY, f"{REPO}/actions/permissions/workflow": repo_settings.WORKFLOW}


def test_a_matching_repo_is_not_written_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = fake_gh(tmp_path, monkeypatch, [])
    root = project(tmp_path, "https://github.com/djdk-inc/new-thing")
    repo_settings.apply(root)
    repo_settings.apply(root)
    assert json.loads(state.read_text())["writes"] == 2


def test_a_setting_github_ignores_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_gh(tmp_path, monkeypatch, ["allow_auto_merge"])
    result = repo_settings.apply(project(tmp_path, "git@github.com:djdk-inc/new-thing.git"))
    assert "allow_auto_merge" in result and "delete_branch_on_merge" not in result


def test_a_repo_outside_the_org_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = fake_gh(tmp_path, monkeypatch, [])
    repo_settings.apply(project(tmp_path, "git@github.com:someone/new-thing.git"))
    assert json.loads(state.read_text())["writes"] == 0
