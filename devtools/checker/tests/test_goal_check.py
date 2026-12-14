"""End-to-end tests: drive goal_check.py through its CLI on synthetic fixtures.

Each test owns a temp repo. The LLM judge is faked at the edge by a small
script that reads the prompt on stdin, so the suite is hermetic and free.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "goal_check.py"
PY = sys.executable

FAKE_JUDGE = textwrap.dedent(
    """
    import sys
    prompt = sys.stdin.read()
    print("Evidence read.")
    print("VERDICT: PASS" if "GOOD" in prompt else "VERDICT: FAIL")
    """
)

# Passes on the first call, fails on the second: a judge that is not stable.
FLAKY_JUDGE = textwrap.dedent(
    """
    import pathlib, sys
    sys.stdin.read()
    counter = pathlib.Path("judge_calls")
    n = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(n + 1))
    print("VERDICT: PASS" if n == 0 else "VERDICT: FAIL")
    """
)


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([PY, str(CHECKER), *args], cwd=repo, capture_output=True, text=True, timeout=60, check=False)


def last_line(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stdout.strip().splitlines()[-1]


def write_spec(repo: Path, body: str, judge: str = "judge.py") -> Path:
    head = textwrap.dedent(
        f"""
        [goal]
        name = "fixture goal"
        outcome = "The fixture does what it says."
        judge_cmd = ["{PY}", "{judge}"]
        """
    )
    spec = repo / "goal.toml"
    spec.write_text(head + textwrap.dedent(body), encoding="utf-8")
    return spec


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "judge.py").write_text(FAKE_JUDGE, encoding="utf-8")
    (tmp_path / "flaky.py").write_text(FLAKY_JUDGE, encoding="utf-8")
    return tmp_path


# --- verdicts --------------------------------------------------------------


def test_all_green_mixed_kinds_passes(repo: Path) -> None:
    (repo / "README.md").write_text("GOOD docs\n", encoding="utf-8")
    write_spec(
        repo,
        f"""
        [[check]]
        id = "unit"
        kind = "test"
        run = "{PY} -c 'pass'"

        [[check]]
        id = "quality"
        kind = "eval"
        run = "{PY} -c 'import json; print(json.dumps({{\\"metrics\\": {{\\"f1\\": 0.91}}}}))'"
        score = "metrics.f1"
        min = 0.9

        [[check]]
        id = "docs"
        kind = "judge"
        rubric = "The README says GOOD."
        evidence = ["README.md"]
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 0, proc.stdout
    assert last_line(proc).startswith("GOAL CHECK: PASS 3/3 digest=")
    assert "metrics.f1=0.91" in proc.stdout
    assert "3/3 samples PASS" in proc.stdout


def test_failing_test_fails_and_names_it(repo: Path) -> None:
    write_spec(
        repo,
        f"""
        [[check]]
        id = "ok"
        kind = "test"
        run = "{PY} -c 'pass'"

        [[check]]
        id = "broken"
        kind = "test"
        run = "{PY} -c 'print(\\"boom detail\\"); raise SystemExit(3)'"
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert "GOAL CHECK: FAIL 1/2" in last_line(proc)
    assert "failed=broken" in last_line(proc)
    assert "boom detail" in proc.stdout  # the session sees why


@pytest.mark.parametrize(
    ("printed", "reason"),
    [
        ('{"score": 0.5}', "score=0.5"),
        ('{"other": 1}', "missing"),
        ('{"score": "high"}', "not a number"),
        ("not json", "not JSON"),
        ("", "not JSON"),
    ],
)
def test_eval_fails_closed(repo: Path, printed: str, reason: str) -> None:
    (repo / "out.txt").write_text(printed, encoding="utf-8")
    write_spec(
        repo,
        f"""
        [[check]]
        id = "ev"
        kind = "eval"
        run = "{PY} -c 'print(open(\\"out.txt\\").read())'"
        score = "score"
        min = 0.8
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert reason in proc.stdout
    assert last_line(proc).startswith("GOAL CHECK: FAIL")


def test_eval_max_bound_for_budgets(repo: Path) -> None:
    write_spec(
        repo,
        f"""
        [[check]]
        id = "latency"
        kind = "eval"
        run = "{PY} -c 'print(\\"{{\\\\\\"p95_ms\\\\\\": 140}}\\")'"
        score = "p95_ms"
        max = 100
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1, proc.stdout
    assert "p95_ms=140 (max 100)" in proc.stdout


def test_judge_needs_every_sample(repo: Path) -> None:
    (repo / "README.md").write_text("GOOD\n", encoding="utf-8")
    write_spec(
        repo,
        """
        [[check]]
        id = "docs"
        kind = "judge"
        rubric = "README says GOOD."
        evidence = ["README.md"]
        samples = 2
        """,
        judge="flaky.py",
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert "1/2 samples PASS [PASS FAIL]" in proc.stdout


def test_judge_without_verdict_line_fails(repo: Path) -> None:
    (repo / "mute.py").write_text("import sys; sys.stdin.read(); print('looks fine to me')", encoding="utf-8")
    (repo / "README.md").write_text("GOOD\n", encoding="utf-8")
    write_spec(
        repo,
        """
        [[check]]
        id = "docs"
        kind = "judge"
        rubric = "README says GOOD."
        evidence = ["README.md"]
        samples = 1
        """,
        judge="mute.py",
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert "NO-VERDICT" in proc.stdout


def test_judge_sees_full_evidence_and_run_output(repo: Path) -> None:
    # The decisive word sits at the end of a long file and in command output.
    (repo / "long.md").write_text("filler\n" * 5000 + "GOOD\n", encoding="utf-8")
    write_spec(
        repo,
        f"""
        [[check]]
        id = "full"
        kind = "judge"
        rubric = "Says GOOD."
        evidence = ["long.md"]
        samples = 1

        [[check]]
        id = "from-run"
        kind = "judge"
        rubric = "Says GOOD."
        run = "{PY} -c 'print(\\"GOOD\\")'"
        samples = 1
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 0, proc.stdout


def test_judge_missing_evidence_fails(repo: Path) -> None:
    write_spec(
        repo,
        """
        [[check]]
        id = "docs"
        kind = "judge"
        rubric = "README says GOOD."
        evidence = ["nope.md"]
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert "evidence file missing: nope.md" in proc.stdout


def test_command_not_found_and_timeout_fail(repo: Path) -> None:
    write_spec(
        repo,
        f"""
        [[check]]
        id = "missing-tool"
        kind = "test"
        run = "definitely-not-a-real-command-xyz"

        [[check]]
        id = "slow"
        kind = "test"
        run = "{PY} -c 'import time; time.sleep(5)'"
        timeout = 0.5
        """,
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 1
    assert "failed=missing-tool,slow" in last_line(proc)
    assert "timed out after 0.5s" in proc.stdout


# --- spec errors fail closed -------------------------------------------------


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("", "no [[check]] entries"),
        ('[[check]]\nid = "a"\nkind = "vibes"\nrun = "true"\n', "kind must be one of"),
        ('[[check]]\nid = "a"\nkind = "test"\nrun = "true"\nmni = 1\n', "unknown keys"),
        ('[[check]]\nid = "a"\nkind = "eval"\nrun = "true"\nscore = "s"\n', "needs min and/or max"),
        ('[[check]]\nid = "a"\nkind = "test"\n', "run is required"),
        ('[[check]]\nid = "a"\nkind = "judge"\nrubric = "r"\n', "needs evidence"),
        (
            '[[check]]\nid = "a"\nkind = "test"\nrun = "true"\n[[check]]\nid = "a"\nkind = "test"\nrun = "true"\n',
            "duplicate id",
        ),
    ],
)
def test_spec_errors(repo: Path, body: str, message: str) -> None:
    write_spec(repo, body)
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 2
    assert message in proc.stdout
    assert last_line(proc) == "GOAL CHECK: SPEC-ERROR"


def test_every_outcome_needs_a_check(repo: Path) -> None:
    spec = repo / "goal.toml"
    spec.write_text(
        textwrap.dedent(
            """
            [goal]
            name = "g"
            outcome = "o"
            outcomes = ["FR-1", "FR-2"]

            [[check]]
            id = "a"
            kind = "test"
            run = "true"
            covers = ["FR-1"]
            """
        ),
        encoding="utf-8",
    )
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 2
    assert "outcomes with no check: ['FR-2']" in proc.stdout

    spec.write_text(spec.read_text().replace('covers = ["FR-1"]', 'covers = ["FR-1", "FR-9"]'))
    proc = run(repo, "check", "goal.toml")
    assert "covers unknown outcomes ['FR-9']" in proc.stdout


def test_frozen_glob_matching_nothing_is_an_error(repo: Path) -> None:
    write_spec(repo, '[[check]]\nid = "a"\nkind = "test"\nrun = "true"\n')
    spec = repo / "goal.toml"
    spec.write_text(spec.read_text().replace("[goal]\n", '[goal]\nfrozen = ["tests/**/*.py"]\n'))
    proc = run(repo, "check", "goal.toml")
    assert proc.returncode == 2
    assert "matches no files" in proc.stdout


# --- freezing and tamper evidence -------------------------------------------


def test_digest_moves_when_a_frozen_test_is_loosened(repo: Path) -> None:
    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_feature.py").write_text("assert 1 + 1 == 2\n", encoding="utf-8")
    write_spec(repo, f'[[check]]\nid = "a"\nkind = "test"\nrun = "{PY} tests/test_feature.py"\n')
    spec = repo / "goal.toml"
    spec.write_text(spec.read_text().replace("[goal]\n", '[goal]\nfrozen = ["tests/**/*.py"]\n'))

    digest = run(repo, "digest", "goal.toml").stdout.strip()
    assert run(repo, "check", "goal.toml", "--expect", digest).returncode == 0

    (tests / "test_feature.py").write_text("assert True\n", encoding="utf-8")
    proc = run(repo, "check", "goal.toml", "--expect", digest)
    assert proc.returncode == 1
    assert "digest-mismatch" in last_line(proc)


def test_digest_moves_when_the_spec_is_edited(repo: Path) -> None:
    write_spec(repo, '[[check]]\nid = "a"\nkind = "eval"\nrun = "true"\nscore = "s"\nmin = 0.9\n')
    before = run(repo, "digest", "goal.toml").stdout.strip()
    spec = repo / "goal.toml"
    spec.write_text(spec.read_text().replace("min = 0.9", "min = 0.1"))
    after = run(repo, "digest", "goal.toml").stdout.strip()
    assert before != after


def test_freeze_requires_red_first_and_prints_goal(repo: Path) -> None:
    write_spec(
        repo,
        f"""
        [[check]]
        id = "new-feature"
        kind = "test"
        run = "{PY} -c 'import os; raise SystemExit(0 if os.path.exists(\\"feature.txt\\") else 1)'"

        [[check]]
        id = "existing"
        kind = "test"
        run = "{PY} -c 'pass'"
        guard = true
        """,
    )
    proc = run(repo, "freeze", "goal.toml")
    assert proc.returncode == 0, proc.stdout
    digest = last_line(proc).split("digest=")[1]
    assert last_line(proc) == f"GOAL CHECK: FROZEN 2 checks digest={digest}"
    assert f"/goal `python3 {CHECKER} check goal.toml --expect {digest}`" in proc.stdout
    assert f"GOAL CHECK: PASS 2/2 digest={digest}" in proc.stdout

    # Red now; the work makes it green; the same digest still holds.
    assert run(repo, "check", "goal.toml", "--expect", digest).returncode == 1
    (repo / "feature.txt").write_text("done", encoding="utf-8")
    proc = run(repo, "check", "goal.toml", "--expect", digest)
    assert last_line(proc) == f"GOAL CHECK: PASS 2/2 digest={digest}"


def test_freeze_refuses_a_check_that_is_already_green(repo: Path) -> None:
    write_spec(repo, f'[[check]]\nid = "vacuous"\nkind = "test"\nrun = "{PY} -c \'pass\'"\n')
    proc = run(repo, "freeze", "goal.toml")
    assert proc.returncode == 2
    assert "vacuous: already green before the work" in proc.stdout
    assert "/goal" not in proc.stdout


def test_freeze_refuses_a_red_guard(repo: Path) -> None:
    write_spec(repo, '[[check]]\nid = "g"\nkind = "test"\nrun = "false"\nguard = true\n')
    proc = run(repo, "freeze", "goal.toml")
    assert proc.returncode == 2
    assert "g: guard is red" in proc.stdout


def test_only_is_partial_never_pass(repo: Path) -> None:
    write_spec(
        repo,
        '[[check]]\nid = "a"\nkind = "test"\nrun = "true"\n[[check]]\nid = "b"\nkind = "test"\nrun = "false"\n',
    )
    proc = run(repo, "check", "goal.toml", "--only", "a")
    assert proc.returncode == 0
    assert last_line(proc).startswith("GOAL CHECK: PARTIAL 1/1 of 2")
    assert "PASS" not in last_line(proc)

    proc = run(repo, "check", "goal.toml", "--only", "b")
    assert proc.returncode == 1
    assert last_line(proc).startswith("GOAL CHECK: PARTIAL 0/1 of 2")


def test_json_report_and_determinism(repo: Path) -> None:
    write_spec(repo, '[[check]]\nid = "a"\nkind = "test"\nrun = "true"\n')
    first = run(repo, "check", "goal.toml", "--json", "r1.json")
    second = run(repo, "check", "goal.toml", "--json", "r2.json")
    assert last_line(first) == last_line(second)
    report = (repo / "r1.json").read_text()
    assert '"passed": 1' in report
    assert '"partial": false' in report


def test_example_spec_is_valid(repo: Path) -> None:
    # Parsing passes every rule; only the frozen files are absent in a bare repo.
    example = CHECKER.parent / "goal.example.toml"
    proc = run(repo, "digest", str(example))
    assert proc.returncode == 2
    assert "frozen pattern matches no files: 'tests/e2e/test_search.py'" in proc.stdout
