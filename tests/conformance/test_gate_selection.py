import json
import os
import subprocess
from pathlib import Path

from scripts.gate import ROOT, STEP_ENV, plan_for, pushed_ranges, semgrep, skipped

NULL = "0" * 40


def names(changed: tuple[str, ...] | None, full: bool = False) -> tuple[str, list[str]]:
    plan = plan_for(changed, full)
    return plan.selection, [step.name for step in (*plan.steps, *plan.after)]


def test_documents_only_runs_the_supply_chain_checks_the_identity_scan_and_the_fr_group_check() -> None:
    assert names(("README.md", "docs/notes.md", "LICENSE")) == ("documents", ["mirror", "pins", "frgroup", "semgrep"])


def test_app_source_runs_the_full_suite() -> None:
    selection, steps = names(("src/python/main.py",))
    assert selection == "full"
    assert {"check", "lint", "format", "pyright", "ast-grep", "conformance", "tests", "evals"} <= set(steps)
    assert {"lock", "mirror", "pins", "frlint", "frgroup", "gitleaks", "audit"} <= set(steps)


def test_a_product_change_runs_the_fr_contract_check() -> None:
    assert names(("PRODUCT.md",)) == ("documents", ["frlint", "mirror", "pins", "frgroup", "semgrep"])
    assert "frlint" in names(("PRODUCT.md", "tests/unit/test_main.py"))[1]
    assert names(("PRODUCT/PROJECT.md",)) == ("documents", ["frlint", "mirror", "pins", "frgroup", "semgrep"])


def test_a_devtools_change_runs_the_devtools_gate_and_not_the_template_suite() -> None:
    selection, steps = names(("devtools/land/__init__.py",))
    assert selection == "devtools"
    assert steps == ["check", "devtools", "mirror", "pins", "frgroup", "gitleaks", "semgrep"]
    assert "devtools" in names(("devtools/PRODUCT.md",))[1]
    assert "devtools" in names(("src/python/main.py",))[1]
    assert "devtools" not in names(("README.md",))[1]


def test_every_push_checks_one_fr_group_per_branch() -> None:
    for changed in (("README.md",), ("tests/unit/test_main.py",), ("src/python/main.py",)):
        assert "frgroup" in names(changed)[1]


def test_every_push_runs_mirror_check_and_mirror_pins() -> None:
    for changed in (("README.md",), ("tests/unit/test_main.py",), ("evals/cases.toml",), ("src/python/main.py",)):
        selection, steps = names(changed)
        assert {"mirror", "pins"} <= set(steps), selection


def test_one_test_file_runs_that_file() -> None:
    plan = plan_for(("tests/unit/test_main.py",), False)
    assert plan.selection == "partial"
    tests = next(step for step in plan.steps if step.name == "tests")
    assert tests.cmd[-1] == "tests/unit/test_main.py"


def test_an_unclassified_path_fails_closed_to_full() -> None:
    assert names(("some/new/thing.cfg",))[0] == "full"
    assert names((".github/workflows/ci.yml",))[0] == "full"
    assert names(("tests/conftest.py",))[0] == "full"


def test_an_unknown_base_fails_closed_to_full() -> None:
    assert names(None)[0] == "full"


def test_full_flag_always_runs_the_typecheck() -> None:
    assert "pyright" in names((), full=True)[1]


def test_the_base_is_the_remote_sha_from_the_hook_stdin() -> None:
    line = f"refs/heads/work/x {'a' * 40} refs/heads/work/x {'b' * 40}\n"
    assert pushed_ranges(line, "origin/main") == [("b" * 40, "a" * 40)]


def test_a_new_branch_is_measured_against_the_default_branch() -> None:
    line = f"refs/heads/work/x {'a' * 40} refs/heads/work/x {NULL}\n"
    assert pushed_ranges(line, "origin/main") == [("origin/main", "a" * 40)]


def test_land_pushing_main_is_gated_not_refused() -> None:
    line = f"refs/heads/main {'a' * 40} refs/heads/main {'b' * 40}\n"
    assert pushed_ranges(line, "origin/main") == [("b" * 40, "a" * 40)]


def test_a_deleted_branch_has_nothing_to_gate() -> None:
    assert pushed_ranges(f"(delete) {NULL} refs/heads/work/x {'b' * 40}\n", "origin/main") == []


def test_unreadable_stdin_fails_closed() -> None:
    assert pushed_ranges("garbage\n", "origin/main") is None
    assert names(None)[0] == "full"


def test_semgrep_runs_only_when_its_rules_file_holds_a_rule(tmp_path: Path) -> None:
    rules = tmp_path / "semgrep.yml"
    rules.write_text("rules: []\n")
    assert semgrep([], rules) == ()
    rules.write_text("rules:\n  - id: python-no-eval\n    languages: [python]\n")
    assert [step.name for step in semgrep(["a.py"], rules)] == ["semgrep"]
    assert semgrep(["a.py"], rules)[0].cmd[-1] == "a.py"


def test_an_empty_semgrep_rung_is_skipped_and_named(tmp_path: Path) -> None:
    rules = tmp_path / "semgrep.yml"
    rules.write_text("rules: []\n")
    assert skipped(rules) == [("semgrep", rules)]
    assert "semgrep" in names((), full=True)[1]


def test_a_semgrep_rule_runs_and_rejects_its_canary(tmp_path: Path) -> None:
    rules = tmp_path / "semgrep.yml"
    rules.write_text(
        "rules:\n  - id: canary-no-eval\n    languages: [python]\n    severity: ERROR\n"
        "    message: canary-no-eval fired\n    pattern: eval(...)\n"
    )
    canary = tmp_path / "canary.py"
    canary.write_text("eval('1')\n")
    (step,) = semgrep([str(canary)], rules)
    result = subprocess.run(
        [*step.cmd, "--json"], cwd=ROOT, env={**os.environ, **STEP_ENV}, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert [hit["check_id"].rsplit(".", 1)[-1] for hit in json.loads(result.stdout)["results"]] == ["canary-no-eval"]
