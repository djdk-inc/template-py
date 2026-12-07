import re
import tomllib
from pathlib import Path

from scripts.gate import SETUP, full_plan

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def triggers(workflow: Path) -> set[str]:
    text = workflow.read_text(encoding="utf-8")
    block = re.search(r"^(?:on|\"on\"|'on'):[ \t]*\n((?:[ \t]+.*\n|[ \t]*\n)*)", text, flags=re.MULTILINE)
    assert block is not None, f"{workflow.name}: `on:` must be a block of triggers"
    return set(re.findall(r"^  ([A-Za-z_]+):", block.group(1), flags=re.MULTILINE))


def test_every_workflow_runs_only_by_hand() -> None:
    assert WORKFLOWS, "no workflow files to check"
    assert {workflow.name: triggers(workflow) for workflow in WORKFLOWS} == {
        workflow.name: {"workflow_dispatch"} for workflow in WORKFLOWS
    }


def pre_push_jobs() -> list[dict[str, object]]:
    data = tomllib.loads((ROOT / "lefthook.toml").read_text(encoding="utf-8"))
    return list(data["pre-push"]["jobs"])


def test_the_pre_push_hook_is_the_gate() -> None:
    gate = next(job for job in pre_push_jobs() if "scripts/gate.py --pre-push" in str(job["run"]))
    assert gate["use_stdin"] is True
    assert str(gate["run"]).startswith("unset $(git rev-parse --local-env-vars);")


def test_the_full_gate_runs_every_check_the_workflows_list() -> None:
    commands = " ".join(" ".join(step.cmd) for step in (*SETUP, *full_plan(()).steps))
    workflow_tools = {
        "sync --locked",
        "scripts/setup.py",
        "lock --check",
        "gitleaks",
        "semgrep",
        "scripts/audit.py",
        "zizmor",
    }
    workflow_tools |= {"ruff check", "ruff format --check", "pyright", "pytest", "evals/run.py"}
    assert {tool for tool in workflow_tools if tool not in commands} == set()
