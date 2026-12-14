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
TEST_FILE = re.compile(r"^(tests/(?!conformance/|support/)(.+/)?|goals/)test_[^/]+\.py$")
EVALS = re.compile(r"^evals/")
BUDGET = re.compile(r"perf|budget")
NULL_SHA = re.compile(r"^0+$")
UV = ("uv", "run", "--locked")
PYTEST = (*UV, "pytest", "-q", "-p", "no:cacheprovider")
GITLEAKS = (".venv/bin/gitleaks", "git", "--redact", "--no-banner", ".")
DEVTOOLS_SOURCE = (
    "git+https://github.com/djdk-inc/template-py@31d049c0b593d65a7ad84374750971a1ccf00a09#subdirectory=devtools"
)


def devtools_tool(tool: str, run: str) -> tuple[str, ...]:
    missing = f"echo '{tool} not installed: uv tool install --force {DEVTOOLS_SOURCE}'; exit 1"
    return ("sh", "-c", f"command -v {tool} >/dev/null || {{ {missing}; }}; {run}")


MIRROR = devtools_tool("mirror", "exec mirror check .")
PINS = devtools_tool("mirror", "exec mirror pins .")
FRLINT = devtools_tool("frlint", "exec frlint --check")
PRODUCT = re.compile(r"^PRODUCT(\.md$|/)")
DEVTOOLS = re.compile(r"^devtools/")
DEVTOOLS_GATE = (*UV, "--project", "devtools", "python", "devtools/gate.py")
PUSHED = LOG_DIR / "pushed.txt"
FRGROUP = devtools_tool(
    "frgroup", "if [ -s work/gate/pushed.txt ]; then exec frgroup --stdin <work/gate/pushed.txt; else exec frgroup; fi"
)
SEMGREP_RULES = ROOT / "tools" / "semgrep.yml"
SEMGREP = (*UV, "semgrep", "scan", "--error", "--metrics=off", "--disable-version-check", "--quiet")
SEMGREP_RULE = re.compile(r"^\s*-\s+id:", flags=re.MULTILINE)
OWNER_RULES = Path.home() / ".config" / "semgrep" / "owner.yml"
COMMITS = LOG_DIR / "commits.txt"
PENDING = LOG_DIR / "commit-msg.txt"
COMMIT_FORMAT = "author: %an <%ae>%ncommitter: %cn <%ce>%n%B%n"
STEP_ENV = {
    "SEMGREP_SETTINGS_FILE": "work/semgrep/settings.yml",
    "SEMGREP_LOG_FILE": "work/semgrep/semgrep.log",
    "SEMGREP_VERSION_CACHE_PATH": "work/semgrep/version",
}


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


SETUP = (
    Step("sync", ("uv", "sync", "--locked", "--quiet")),
    Step("setup", (*UV, "python", "scripts/setup.py", "--binaries")),
)


def git(args: list[str]) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def default_base() -> str:
    try:
        return git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"]).strip() or "origin/main"
    except RuntimeError:
        return "origin/main"


def pushed_ranges(stdin: str, default: str) -> list[tuple[str, str]] | None:
    ranges: list[tuple[str, str]] = []
    for line in lines(stdin):
        parts = line.split()
        if len(parts) != 4:
            return None
        local, remote = parts[1], parts[3]
        if NULL_SHA.match(local):
            continue
        ranges.append((default if NULL_SHA.match(remote) else remote, local))
    return ranges


def changed_files(ranges: list[tuple[str, str]] | None) -> tuple[str, ...] | None:
    if ranges is None:
        return None
    try:
        committed = [path for base, head in ranges for path in lines(git(["diff", "--name-only", f"{base}...{head}"]))]
    except RuntimeError:
        return None
    working = lines(git(["diff", "--name-only", "HEAD"]))
    untracked = lines(git(["ls-files", "--others", "--exclude-standard"]))
    return tuple(sorted({*committed, *working, *untracked}))


def test_files(root: Path) -> list[str]:
    return sorted(
        str(path.relative_to(root))
        for path in [*(root / "tests").rglob("test_*.py"), *(root / "goals").glob("test_*.py")]
        if not str(path.relative_to(root)).startswith("tests/conformance/")
    )


def suite(files: list[str]) -> tuple[tuple[Step, ...], tuple[Step, ...]]:
    parallel = [f for f in files if not BUDGET.search(f)]
    serial = [f for f in files if BUDGET.search(f)]
    steps = (Step("tests", (*PYTEST, *parallel)),) if parallel else ()
    after = (Step("budget-tests", (*PYTEST, *serial)),) if serial else ()
    return steps, after


def semgrep(paths: list[str], rules: Path = SEMGREP_RULES, owner: Path = OWNER_RULES) -> tuple[Step, ...]:
    if not SEMGREP_RULE.search(rules.read_text(encoding="utf-8")):
        return ()
    config = shown(rules) if rules.is_relative_to(ROOT) else str(rules)
    private = ("--config", str(owner)) if owner.is_file() else ()
    return (Step("semgrep", (*SEMGREP, "--config", config, *private, *paths)),)


def shown(path: Path) -> str:
    if path.is_relative_to(ROOT):
        return str(path.relative_to(ROOT))
    return f"~/{path.relative_to(Path.home())}" if path.is_relative_to(Path.home()) else str(path)


SKIPPED_REASON = {"semgrep": "no rules in", "owner rules": "none at"}


def skipped(rules: Path = SEMGREP_RULES, owner: Path = OWNER_RULES) -> list[tuple[str, Path]]:
    if not semgrep([], rules, owner):
        return [("semgrep", rules)]
    return [] if owner.is_file() else [("owner rules", owner)]


def pushed_commits(base: str, head: str) -> str:
    try:
        return git(["log", f"--format={COMMIT_FORMAT}", f"{base}..{head}"])
    except RuntimeError:
        return git(["log", f"--format={COMMIT_FORMAT}", head])


def record_path(record: Path) -> str:
    return str(record.relative_to(ROOT)) if record.is_relative_to(ROOT) else str(record)


def commit_record(ranges: list[tuple[str, str]], record: Path = COMMITS) -> list[str]:
    text = "".join(pushed_commits(base, head) for base, head in ranges)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(text, encoding="utf-8")
    return [record_path(record)]


def pending_commit(message: Path, record: Path = PENDING) -> list[str]:
    author, committer = (
        git(["var", name]).strip().rsplit(" ", 2)[0] for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")
    )
    record.parent.mkdir(parents=True, exist_ok=True)
    text = message.read_text(encoding="utf-8")
    record.write_text(f"author: {author}\ncommitter: {committer}\n{text}", encoding="utf-8")
    return [record_path(record)]


def identity(paths: list[str]) -> tuple[Step, ...]:
    return semgrep([*paths, record_path(COMMITS)])


def lint(paths: list[str]) -> tuple[Step, Step]:
    targets = paths or ["."]
    return Step("lint", (*UV, "ruff", "check", *targets)), Step("format", (*UV, "ruff", "format", "--check", *targets))


def check(ranges: list[tuple[str, str]]) -> Step:
    diffs = [arg for base, head in ranges for arg in ("--diff", f"{base}...{head}")]
    return Step("check", (*UV, "python", "scripts/check.py", *diffs))


def supply_chain() -> tuple[Step, Step]:
    return Step("mirror", MIRROR), Step("pins", PINS)


def plan_for(
    changed: tuple[str, ...] | None, full: bool, root: Path = ROOT, ranges: list[tuple[str, str]] | None = None
) -> Plan:
    if changed is None or full:
        return full_plan(changed or (), ranges or [])
    live = [path for path in changed if not DOCS.search(path)]
    if not live:
        documents = [path for path in changed if (root / path).is_file()]
        product = (Step("frlint", FRLINT),) if any(PRODUCT.search(path) for path in changed) else ()
        tools = (Step("devtools", DEVTOOLS_GATE),) if any(DEVTOOLS.search(path) for path in changed) else ()
        checks = (*product, *tools, *supply_chain(), Step("frgroup", FRGROUP), *identity(documents))
        return Plan(changed, "documents", checks, ())
    if all(DEVTOOLS.search(path) for path in live):
        files = [path for path in changed if (root / path).is_file()]
        toolchain = (
            check(ranges or []),
            Step("devtools", DEVTOOLS_GATE),
            *supply_chain(),
            Step("frgroup", FRGROUP),
            Step("gitleaks", GITLEAKS),
            *identity(files),
        )
        return Plan(changed, "devtools", toolchain, ())
    if any(not (TEST_FILE.search(path) or EVALS.search(path)) for path in live):
        return full_plan(changed, ranges)
    tests = [path for path in live if TEST_FILE.search(path) and (root / path).is_file()]
    python = [path for path in live if path.endswith(".py") and (root / path).is_file()]
    steps: list[Step] = [
        check(ranges or []),
        *lint(python),
        Step("pyright", (*UV, "pyright")),
        Step("ast-grep", (*UV, "ast-grep", "scan", *python)),
        Step("conformance", (*PYTEST, "-n", "auto", "tests/conformance")),
        Step("gitleaks", GITLEAKS),
        *supply_chain(),
        Step("frgroup", FRGROUP),
    ]
    steps.extend(identity([path for path in changed if (root / path).is_file()]))
    if any(PRODUCT.search(path) for path in changed):
        steps.append(Step("frlint", FRLINT))
    tested, after = suite(tests)
    steps.extend(tested)
    if any(EVALS.search(path) for path in live):
        steps.append(Step("evals", (*UV, "python", "evals/run.py")))
    return Plan(changed, "partial", tuple(steps), after)


def full_plan(changed: tuple[str, ...], ranges: list[tuple[str, str]] | None = None) -> Plan:
    tested, after = suite(test_files(ROOT))
    steps = (
        check(ranges or []),
        *lint([]),
        Step("pyright", (*UV, "pyright")),
        Step("ast-grep", (*UV, "ast-grep", "scan", "--no-ignore", "hidden")),
        Step("conformance", (*PYTEST, "-n", "auto", "tests/conformance")),
        *tested,
        Step("evals", (*UV, "python", "evals/run.py")),
        Step("lock", ("uv", "lock", "--check")),
        *supply_chain(),
        Step("frlint", FRLINT),
        Step("frgroup", FRGROUP),
        Step("gitleaks", GITLEAKS),
        *identity(["."]),
        Step("audit", (*UV, "python", "scripts/audit.py")),
        *((Step("devtools", DEVTOOLS_GATE),) if (ROOT / "devtools" / "gate.py").is_file() else ()),
    )
    return Plan(changed, "full", steps, after)


def describe(plan: Plan) -> None:
    sys.stdout.write(f"{len(plan.changed)} changed files\nselection: {plan.selection}\n")
    for step in SETUP:
        sys.stdout.write(f"  first:      {step.name} — {' '.join(step.cmd)}\n")
    for step in plan.steps:
        sys.stdout.write(f"  concurrent: {step.name} — {' '.join(step.cmd)}\n")
    for step in plan.after:
        sys.stdout.write(f"  after:      {step.name} — {' '.join(step.cmd)}\n")
    for rung, path in skipped():
        sys.stdout.write(f"  skipped:    {rung} — {SKIPPED_REASON[rung]} {shown(path)}\n")
    sys.stdout.flush()


def execute(step: Step) -> Result:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{step.name}.log"
    started = time.monotonic()
    with log.open("w", encoding="utf-8") as handle:
        code = subprocess.run(
            step.cmd, cwd=ROOT, env={**os.environ, **STEP_ENV}, stdout=handle, stderr=subprocess.STDOUT, check=False
        ).returncode
    seconds = time.monotonic() - started
    sys.stdout.write(f"{'PASS' if code == 0 else 'FAIL'}  {step.name:<13} {seconds:6.1f}s  {log.relative_to(ROOT)}\n")
    sys.stdout.flush()
    return Result(step, code, seconds, log)


def budget_seconds() -> float:
    data = tomllib.loads((ROOT / "budgets.toml").read_text(encoding="utf-8"))
    return float(data["gate"]["full_seconds"])


def run_steps(plan: Plan) -> list[Result]:
    results: list[Result] = []
    for step in SETUP:
        results.append(execute(step))
        if results[-1].code != 0:
            return results
    with ThreadPoolExecutor(max_workers=max(1, len(plan.steps))) as pool:
        results.extend(pool.map(execute, plan.steps))
    results.extend(execute(step) for step in plan.after)
    return results


def run_gate(plan: Plan) -> bool:
    describe(plan)
    started = time.monotonic()
    results = run_steps(plan)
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
    named = f" (failed: {', '.join(result.step.name for result in failed)})" if failed else ""
    sys.stdout.write(f"gate {'GREEN' if green else 'RED'}: {passed}/{len(results)} steps in {wall:.1f}s{named}\n")
    return green


def keep_pushed(stdin: str, record: Path = PUSHED) -> None:
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(stdin, encoding="utf-8")


def ranges_for(argv: list[str]) -> list[tuple[str, str]] | None:
    default = default_base()
    keep_pushed("")
    if "--pre-push" in argv:
        stdin = "" if sys.stdin.isatty() else sys.stdin.read()
        keep_pushed(stdin)
        return pushed_ranges(stdin, default) if stdin.strip() else [(default, "HEAD")]
    base = argv[argv.index("--base") + 1] if "--base" in argv else os.environ.get("GATE_BASE", default)
    return [(base, "HEAD")]


def commit_check(message: Path) -> int:
    codes = [
        subprocess.run(step.cmd, cwd=ROOT, env={**os.environ, **STEP_ENV}, check=False).returncode
        for step in semgrep(pending_commit(message))
    ]
    return max(codes, default=0)


def main(argv: list[str]) -> int:
    if "--commit-msg" in argv:
        return commit_check(Path(argv[argv.index("--commit-msg") + 1]).resolve())
    ranges = ranges_for(argv)
    pushed = ranges if ranges is not None else [(default_base(), "HEAD")]
    plan = plan_for(changed_files(ranges), "--full" in argv, ranges=pushed)
    if "--dry-run" in argv:
        describe(plan)
        return 0
    commit_record(pushed)
    return 0 if run_gate(plan) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
