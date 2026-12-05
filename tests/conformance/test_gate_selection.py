from scripts.gate import plan_for


def names(changed: tuple[str, ...] | None, full: bool = False) -> tuple[str, list[str]]:
    plan = plan_for(changed, full)
    return plan.selection, [step.name for step in (*plan.steps, *plan.after)]


def test_documents_only_runs_nothing() -> None:
    assert names(("README.md", "docs/notes.md", "LICENSE")) == ("none", [])


def test_app_source_runs_the_full_suite() -> None:
    selection, steps = names(("src/python/main.py",))
    assert selection == "full"
    assert {"check", "lint", "pyright", "ast-grep", "conformance", "tests", "evals"} <= set(steps)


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
