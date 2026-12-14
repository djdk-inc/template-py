from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from policy import check, main

CASES = Path(__file__).with_name("cases")
CASE_SET = cast(list[dict[str, str]], tomllib.loads((CASES.parent.parent / "cases.toml").read_text())["case"])


def test_every_fixture_repo_is_a_case() -> None:
    assert sorted(p.name for p in CASES.iterdir() if p.is_dir()) == sorted(c["input"] for c in CASE_SET)


@pytest.mark.parametrize("case", CASE_SET, ids=[c["input"] for c in CASE_SET])
def test_case(case: dict[str, str]) -> None:
    """policy/cases.toml: a pass has no failure; a fail has exactly the one it names as "<policy>: <check>"."""
    _, fails = check(CASES / case["input"])
    got = [f"{f.policy}: {f.check}" for f in fails]
    assert got == ([] if case["expect"] == "pass" else [case["reason"]]), [str(f) for f in fails]


def test_an_empty_registry_with_no_rung_files_passes(capsys: Any) -> None:
    assert main(["--repo", str(CASES / "empty")]) == 0
    assert "POLICY: PASS (0 policies, rungs 0/1/2: 0/0/0)" in capsys.readouterr().out


def test_failure_exits_non_zero_naming_policy_and_check(capsys: Any) -> None:
    assert main(["--repo", str(CASES / "no-entry-semgrep")]) == 1
    out = capsys.readouterr().out
    assert "POLICY FAIL no-exec: no-entry: semgrep rule in tools/semgrep.yml has no policy.toml entry" in out
    assert "POLICY: FAIL (1)" in out


def test_a_missing_tool_fails_closed() -> None:
    _, fails = check(CASES / "pass", which=lambda _name: None)
    assert {(f.policy, f.check) for f in fails} == {
        ("no-eval", "tool-missing"),
        ("no-print", "tool-missing"),
        ("PLR2004", "tool-missing"),
    }


def test_a_repo_without_policy_toml_fails(tmp_path: Path) -> None:
    _, fails = check(tmp_path)
    assert [(f.policy, f.check) for f in fails] == [("policy.toml", "registry")]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[[policy]]\nid = "x"\nrung = 3\nlocation = "a"\n', "rung must be 0, 1 or 2"),
        ('[[policy]]\nid = "x"\nrung = 0\n', "id and location are required"),
        ('[[policy]]\nid = "x"\nrung = 0\nlocation = "a"\nowner = "me"\n', "unknown fields"),
        ('[[policy]]\nid = "x"\nrung = 0\nlocation = "a"\nwhen = ["("]\n', "when pattern"),
        ("[rules]\nx = 1\n", "unknown top-level keys"),
    ],
)
def test_a_malformed_registry_fails_naming_the_entry(tmp_path: Path, body: str, message: str) -> None:
    (tmp_path / "policy.toml").write_text(body)
    _, fails = check(tmp_path)
    assert len(fails) == 1 and fails[0].check == "registry" and message in fails[0].detail


def test_a_rung_zero_policy_needs_its_prose(tmp_path: Path) -> None:
    (tmp_path / "policy.toml").write_text('[[policy]]\nid = "x"\nrung = 0\nlocation = "AGENTS.md#x"\n')
    _, fails = check(tmp_path)
    assert [(f.policy, f.check) for f in fails] == [("x", "location")]
    (tmp_path / "AGENTS.md").write_text("# x\n")
    assert check(tmp_path)[1] == []


def test_an_entry_whose_rule_is_gone_fails(tmp_path: Path) -> None:
    (tmp_path / "policy.toml").write_text(
        '[[policy]]\nid = "gone"\nrung = 1\nlocation = "tools/semgrep.yml"\ncanary = "c.py"\nevidence = "e"\n'
    )
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "semgrep.yml").write_text("rules: []\n")
    (tmp_path / "c.py").write_text("x = 1\n")
    _, fails = check(tmp_path)
    assert [(f.policy, f.check) for f in fails] == [("gone", "no-rule")]
