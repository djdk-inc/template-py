import os
import re
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "work" / "gate"
DOCS = re.compile(r"(\.md$|^LICENSE$|^docs/)")
TEST_FILE = re.compile(r"^tests/(?!conformance/|support/)(.+/)?test_[^/]+\.py$")
EVALS = re.compile(r"^evals/")
BUDGET = re.compile(r"perf|budget")
PYTEST = ("uv", "run", "pytest", "-q", "-p", "no:cacheprovider")


@dataclass(frozen=True)
class Step:
    name: str
    cmd: tuple[str, ...]


@dataclass(frozen=True)
class Plan:
    changed: tuple[str, ...]
    selection: str
    steps: tuple[Step, ...]
    after: tuple[Step, ...]


@dataclass(frozen=True)
class Result:
    step: Step
    code: int
    seconds: float
    log: Path


def git(args: list[str]) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def changed_files(base: str) -> tuple[str, ...] | None:
    try:
        committed = lines(git(["diff", "--name-only", f"{base}...HEAD"]))
    except RuntimeError:
        return None
    working = lines(git(["diff", "--name-only", "HEAD"]))
    untracked = lines(git(["ls-files", "--others", "--exclude-standard"]))
    return tuple(sorted({*committed, *working, *untracked}))


def test_files(root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(root))
        for path in (root / "tests").rglob("test_*.py")
        if not str(path.relative_to(root)).startswith("tests/conformance/")
    )


def suite(files: list[str]) -> tuple[tuple[Step, ...], tuple[Step, ...]]:
    parallel = [f for f in files if not BUDGET.search(f)]
    serial = [f for f in files if BUDGET.search(f)]
    steps = (Step("tests", (*PYTEST, "-n", "auto", "--dist", "loadfile", *parallel)),) if parallel else ()
    after = (Step("budget-tests", (*PYTEST, *serial)),) if serial else ()
    return steps, after


def plan_for(changed: tuple[str, ...] | None, full: bool, root: Path = ROOT) -> Plan:
    if changed is None or full:
        return full_plan(changed or ())
    live = [path for path in changed if not DOCS.search(path)]
    if not live:
        return Plan(changed, "none", (), ())
    if any(not (TEST_FILE.search(path) or EVALS.search(path)) for path in live):
        return full_plan(changed)
    tests = [path for path in live if TEST_FILE.search(path) and (root / path).is_file()]
    python = [path for path in live if path.endswith(".py") and (root / path).is_file()]
    steps: list[Step] = [
        Step("check", ("uv", "run", "python", "scripts/check.py")),
        Step(
            "lint",
            ("sh", "-c", f"uv run ruff check {' '.join(python)} && uv run ruff format --check {' '.join(python)}"),
        ),
        Step("pyright", ("uv", "run", "pyright")),
        Step("ast-grep", ("uv", "run", "ast-grep", "scan", *python)),
        Step("conformance", (*PYTEST, "tests/conformance")),
    ]
    tested, after = suite(tests)
    steps.extend(tested)
    if any(EVALS.search(path) for path in live):
        steps.append(Step("evals", ("uv", "run", "python", "evals/run.py")))
    return Plan(changed, "partial", tuple(steps), after)


def full_plan(changed: tuple[str, ...]) -> Plan:
    tested, after = suite(test_files(ROOT))
    steps = (
        Step("check", ("uv", "run", "python", "scripts/check.py")),
        Step("lint", ("sh", "-c", "uv run ruff check . && uv run ruff format --check .")),
        Step("pyright", ("uv", "run", "pyright")),
        Step("ast-grep", ("uv", "run", "ast-grep", "scan")),
        Step("conformance", (*PYTEST, "tests/conformance")),
        *tested,
        Step("evals", ("uv", "run", "python", "evals/run.py")),
    )
    return Plan(changed, "full", steps, after)


def describe(plan: Plan) -> None:
    sys.stdout.write(f"{len(plan.changed)} changed files\nselection: {plan.selection}\n")
    if plan.selection == "none":
        sys.stdout.write("  nothing to run (documents only)\n")
    for step in plan.steps:
        sys.stdout.write(f"  concurrent: {step.name} — {' '.join(step.cmd)}\n")
    for step in plan.after:
        sys.stdout.write(f"  after:      {step.name} — {' '.join(step.cmd)}\n")
    sys.stdout.flush()


def execute(step: Step) -> Result:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{step.name}.log"
    started = time.monotonic()
    with log.open("w", encoding="utf-8") as handle:
        code = subprocess.run(step.cmd, cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT, check=False).returncode
    seconds = time.monotonic() - started
    sys.stdout.write(f"{'PASS' if code == 0 else 'FAIL'}  {step.name:<13} {seconds:6.1f}s  {log.relative_to(ROOT)}\n")
    sys.stdout.flush()
    return Result(step, code, seconds, log)


def budget_seconds() -> float:
    data = tomllib.loads((ROOT / "budgets.toml").read_text(encoding="utf-8"))
    return float(data["gate"]["full_seconds"])


def run_gate(plan: Plan) -> bool:
    describe(plan)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, len(plan.steps))) as pool:
        results = list(pool.map(execute, plan.steps))
    results.extend(execute(step) for step in plan.after)
    wall = time.monotonic() - started
    failed = [result for result in results if result.code != 0]
    for result in failed:
        tail = "\n".join(result.log.read_text(encoding="utf-8").splitlines()[-25:])
        sys.stdout.write(f"--- {result.step.name} ({result.log.relative_to(ROOT)})\n{tail}\n")
    over = plan.selection == "full" and wall > budget_seconds()
    if over:
        sys.stdout.write(f"FAIL  budget gate.full_seconds: {wall:.1f}s > {budget_seconds():.0f}s (budgets.toml)\n")
    green = not failed and not over
    passed = len(results) - len(failed)
    sys.stdout.write(f"gate {'GREEN' if green else 'RED'}: {passed}/{len(results)} steps in {wall:.1f}s\n")
    return green


def main(argv: list[str]) -> int:
    base = argv[argv.index("--base") + 1] if "--base" in argv else os.environ.get("GATE_BASE", "origin/main")
    plan = plan_for(changed_files(base), "--full" in argv)
    if "--dry-run" in argv:
        describe(plan)
        return 0
    return 0 if run_gate(plan) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
