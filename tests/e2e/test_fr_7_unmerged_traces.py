import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from traces.record import source_commit

ROOT = Path(__file__).resolve().parents[2]
TRACES = ROOT / "src" / "python" / "traces"

SHOP = """
from traces import Recorder


def order(rec: Recorder, item: str) -> dict[str, str]:
    return {"item": rec.read("store", item, lambda: item)}
"""

RECORD = """
from traces import run
from shop import order

print(run("order", order, {"item": "tofu"})[1])
"""


def clean_env() -> dict[str, str]:
    return {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "PYTHONPATH": f"{ROOT / 'src' / 'python'}:.",
        "TRACES_KEY": "e2e-only-trace-key",
    }


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        env=clean_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit(repo: Path, note: str) -> str:
    (repo / "note.txt").write_text(note, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", note)
    return git(repo, "rev-parse", "HEAD")


def repo_with_shop(tmp: Path) -> Path:
    git(tmp, "init", "-b", "main")
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "shop"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        '[tool.traces.commands]\norder = "shop:order"\n',
        encoding="utf-8",
    )
    (tmp / "shop.py").write_text(SHOP, encoding="utf-8")
    (tmp / "record.py").write_text(RECORD, encoding="utf-8")
    (tmp / ".gitignore").write_text("traces/\n__pycache__/\n", encoding="utf-8")
    commit(tmp, "first")
    return tmp


def record(repo: Path) -> Path:
    done = subprocess.run(
        [sys.executable, "record.py"], cwd=repo, env=clean_env(), capture_output=True, text=True, check=True
    )
    return Path(done.stdout.strip().splitlines()[-1])


def replay(repo: Path) -> dict[str, str]:
    done = subprocess.run(
        [sys.executable, str(TRACES), "replay", "--all", "--json"],
        cwd=repo,
        env=clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    return json.loads(done.stdout)["results"][0]


def test_fr_7_a_trace_records_the_full_commit_it_was_recorded_at(tmp_path: Path) -> None:
    repo = repo_with_shop(tmp_path)
    trace = json.loads(record(repo).read_text(encoding="utf-8"))
    assert trace["commit"] == git(repo, "rev-parse", "HEAD")


def test_fr_7_a_trace_recorded_at_an_unmerged_commit_is_listed_not_replayable(tmp_path: Path) -> None:
    repo = repo_with_shop(tmp_path)
    git(repo, "checkout", "-b", "feature")
    recorded_at = commit(repo, "feature work")
    record(repo)
    git(repo, "checkout", "main")
    result = replay(repo)
    assert result["status"] == "NOT-REPLAYABLE"
    assert result["reason"] == f"recorded at {recorded_at[:10]}, which this build does not contain (an unmerged branch)"


def test_fr_7_a_trace_recorded_at_an_ancestor_commit_is_scored(tmp_path: Path) -> None:
    repo = repo_with_shop(tmp_path)
    record(repo)
    commit(repo, "later work")
    assert replay(repo)["status"] == "PASS"


def test_fr_7_a_trace_recorded_at_the_build_commit_is_scored(tmp_path: Path) -> None:
    repo = repo_with_shop(tmp_path)
    record(repo)
    assert replay(repo)["status"] == "PASS"


def test_fr_7_a_trace_with_no_recorded_commit_is_scored(tmp_path: Path) -> None:
    repo = repo_with_shop(tmp_path)
    path = record(repo)
    trace = json.loads(path.read_text(encoding="utf-8"))
    del trace["commit"]
    path.write_text(json.dumps(trace), encoding="utf-8")
    assert replay(repo)["status"] == "PASS"


def test_fr_7_a_bogus_git_dir_in_the_environment_does_not_redirect_the_git_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repo_with_shop(tmp_path)
    expected = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "no-such-git-dir"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "no-such-tree"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "no-such-index"))
    assert source_commit(repo) == expected
