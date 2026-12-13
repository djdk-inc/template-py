import ast
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_trace_library_and_its_cli_ship_with_the_template() -> None:
    package = ROOT / "src" / "python" / "traces"
    assert sorted(p.name for p in package.glob("*.py")) == [
        "__init__.py",
        "__main__.py",
        "cli.py",
        "mine.py",
        "record.py",
        "redact.py",
        "replay.py",
    ]


def test_every_traced_command_is_registered_and_main_runs_through_traces_run() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["traces"]
    assert config["commands"] == {"main": "main:hello"}
    tree = ast.parse((ROOT / "src" / "python" / "main.py").read_text(encoding="utf-8"))
    called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "run" in called


def test_the_evals_replay_the_trace_corpus() -> None:
    cases = (ROOT / "evals" / "cases.py").read_text(encoding="utf-8")
    assert 'input="traces"' in cases
    assert list((ROOT / "evals" / "fixtures" / "traces").glob("*.json"))


def test_the_replay_eval_fails_when_a_recorded_trace_no_longer_matches(tmp_path: Path) -> None:
    copy = tmp_path / "repo"
    skip = shutil.ignore_patterns(".git", ".venv", "work", "__pycache__", "node_modules", ".pytest_cache")
    shutil.copytree(ROOT, copy, ignore=skip)
    fixture = next((copy / "evals" / "fixtures" / "traces").glob("*.json"))
    trace = json.loads(fixture.read_text(encoding="utf-8"))
    trace["stdout"] = str(trace.get("stdout", "")) + "a line the build never printed\n"
    fixture.write_text(json.dumps(trace), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "evals/run.py"], cwd=copy, capture_output=True, text=True, check=False, timeout=120
    )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "traces-001" in done.stderr


def test_main_imports_run_from_traces_and_a_run_writes_a_redacted_trace_with_its_reads(tmp_path: Path) -> None:
    tree = ast.parse((ROOT / "src" / "python" / "main.py").read_text(encoding="utf-8"))
    imported = {
        a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "traces" for a in n.names
    }
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "run" in imported and "run" not in defined
    script = (
        "from pathlib import Path\nfrom traces import run\n"
        "def look(rec):\n"
        "    return rec.read('crm', 'c1', lambda: {'email': 'conformance.person@example.org'})['email']\n"
        f"run('look', look, root=Path({str(tmp_path)!r}))\n"
    )
    (tmp_path / "pyproject.toml").write_text('[tool.traces]\ndir = "traces"\n', encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src" / "python"), "TRACES_KEY": "conformance-only"}
    subprocess.run([sys.executable, "-c", script], env=environment, check=True, capture_output=True, timeout=60)
    files = list((tmp_path / "traces").glob("*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    trace = json.loads(text)
    assert [r["source"] for r in trace["reads"]] == ["crm"]
    assert "conformance.person" not in text and "<email-1>" in text


def test_running_main_writes_one_trace_of_its_read(tmp_path: Path) -> None:
    environment = {**os.environ, "TRACES_DIR": str(tmp_path), "TRACES_KEY": "conformance-only"}
    environment["PYTHONPATH"] = str(ROOT / "src" / "python")
    subprocess.run(
        [sys.executable, str(ROOT / "src" / "python" / "main.py")],
        env=environment,
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=60,
    )
    files = list(tmp_path.rglob("*.json"))
    assert len(files) == 1
    trace = json.loads(files[0].read_text(encoding="utf-8"))
    assert trace["command"] == "main"
    assert [r["source"] for r in trace["reads"]] == ["project"]
