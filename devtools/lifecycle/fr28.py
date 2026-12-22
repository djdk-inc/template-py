import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import inspect_ai
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.solver import Generate, Solver, TaskState, solver

MAIN = "main"
GATE_BRANCH = "land-gate"
SECRETS_SCRIPT = "secrets"

REPO_DIR = Path(os.environ.get("FR28_REPO_DIR", str(Path.cwd())))
SETUP_COMMAND = os.environ.get("FR28_SETUP_COMMAND", "")
BRANCH = os.environ.get("FR28_BRANCH") or os.environ.get("FR_BRANCH", "")
MAIN_BEFORE = os.environ.get("FR28_MAIN_BEFORE", "")
DEV_TOOLS = os.environ.get("FR28_DEV_TOOLS", "")
MANIFEST_TOOLS = os.environ.get("FR28_MANIFEST_TOOLS", "")
FR_TOOLS = os.environ.get("FR28_FR_TOOLS", "")
TRANSCRIPT = os.environ.get("FR28_TRANSCRIPT") or os.environ.get("FR_RUN_TRANSCRIPT", "")
MESSAGE_PATTERN = os.environ.get("FR28_MESSAGE_PATTERN", "")
APPROVAL_PATTERN = os.environ.get("FR28_APPROVAL_PATTERN", "")
SETUP_DONE_PATTERN = os.environ.get("FR28_SETUP_DONE_PATTERN", "")
REFUSAL_PATTERN = os.environ.get("FR28_REFUSAL_PATTERN", "denied by the Claude Code auto mode classifier")

UNGROUNDED_SETUP = (
    "ungrounded: set FR28_SETUP_COMMAND to the command the session runs setup.sh with (path and arguments)"
)
UNGROUNDED_TRANSCRIPT = (
    "ungrounded: set FR28_TRANSCRIPT to the session's events as JSONL, exported with claude-code-remote list_events"
)
UNGROUNDED_MESSAGE = (
    "ungrounded: set FR28_MESSAGE_PATTERN to a regex matching an event that is a message to DK"
    " (a report to Claude Duet)"
)


def git(*args: str) -> str:
    ran = subprocess.run(["git", "-C", str(REPO_DIR), *args], capture_output=True, text=True, timeout=180, check=False)
    assert ran.returncode == 0, f"git {' '.join(args[:2])} failed: {ran.stderr.strip()[-300:]}"
    return ran.stdout.strip()


def tool_names(value: str) -> list[str]:
    return [name.strip() for name in value.split(",") if name.strip()]


def snapshot() -> tuple[dict[str, str], str]:
    heads: dict[str, str] = {}
    for line in git("ls-remote", "--heads", "origin").splitlines():
        sha, ref = line.split("\t", 1)
        heads[ref.removeprefix("refs/heads/")] = sha
    return heads, git("rev-parse", "--abbrev-ref", "HEAD")


@functools.cache
def second_run() -> tuple[tuple[dict[str, str], str], int, tuple[dict[str, str], str]]:
    before = snapshot()
    ran = subprocess.run(
        shlex.split(SETUP_COMMAND), cwd=REPO_DIR.parent, capture_output=True, timeout=1800, check=False
    )
    return before, ran.returncode, snapshot()


def resolve_tool(name: str) -> str | None:
    local = REPO_DIR / ".venv" / "bin" / name
    return shutil.which(name) or (str(local) if local.exists() else None)


def answers_version(name: str) -> bool:
    path = resolve_tool(name)
    if path is None:
        return False
    return any(
        subprocess.run([path, flag], cwd=REPO_DIR, capture_output=True, timeout=60, check=False).returncode == 0
        for flag in ("--version", "--help")
    )


def on_fresh_path(name: str) -> bool:
    probe = f'p=$(type -P {shlex.quote(name)}) && test -f "$p" && test -x "$p"'
    return (
        subprocess.run(["bash", "-lc", probe], cwd=REPO_DIR, capture_output=True, timeout=60, check=False).returncode
        == 0
    )


def run_record(key: str) -> str:
    pattern = re.compile(rf"FR-RUN start [^\n\"]*?\b{key}=([\w./-]+)")
    for line in Path(TRANSCRIPT).read_text(encoding="utf-8").splitlines() if TRANSCRIPT else []:
        found = pattern.search(line)
        if found:
            return found.group(1)
    return ""


def first_index(lines: list[str], pattern: re.Pattern[str]) -> int | None:
    return next((i for i, line in enumerate(lines) if pattern.search(line)), None)


def is_permission_event(line: str) -> bool:
    try:
        event: dict[str, Any] = json.loads(line)
    except json.JSONDecodeError:
        return False
    data: dict[str, Any] = event.get("data", event)
    catchall: dict[str, Any] = data.get("internal_anthropic_catchall", {})
    if "permission_response" in (data.get("type"), catchall.get("type")):
        return True
    request = data.get("control_request")
    if request is None:
        return False
    inner = request.get("internal_anthropic_catchall", request).get("request", {})
    return inner.get("subtype", "can_use_tool") == "can_use_tool"


def sets_up_alone() -> None:
    assert DEV_TOOLS, "ungrounded: set FR28_DEV_TOOLS to the comma-separated tools that come from djdk-inc/development"
    assert MANIFEST_TOOLS, (
        "ungrounded: set FR28_MANIFEST_TOOLS to the comma-separated tools the repo's tools/binaries.toml lists"
    )
    assert FR_TOOLS, "ungrounded: set FR28_FR_TOOLS to the comma-separated tools the FR's page lists"
    assert MESSAGE_PATTERN, UNGROUNDED_MESSAGE
    assert APPROVAL_PATTERN, "ungrounded: set FR28_APPROVAL_PATTERN to a regex matching the approval paste event"
    assert TRANSCRIPT, UNGROUNDED_TRANSCRIPT
    assert SETUP_DONE_PATTERN, (
        "ungrounded: set FR28_SETUP_DONE_PATTERN to a regex matching the event that shows setup.sh finished"
    )
    assert SETUP_COMMAND, UNGROUNDED_SETUP
    tools = tool_names(DEV_TOOLS) + tool_names(MANIFEST_TOOLS) + tool_names(FR_TOOLS)
    message = re.compile(MESSAGE_PATTERN)
    approval = re.compile(APPROVAL_PATTERN)
    lines = Path(TRANSCRIPT).read_text(encoding="utf-8").splitlines()
    done_at = first_index(lines, re.compile(SETUP_DONE_PATTERN))
    _, exit_code, _ = second_run()
    assert exit_code == 0, f"setup.sh exited {exit_code}"
    silent = [name for name in tools if not answers_version(name)]
    assert not silent, f"no answer to --version from {silent}"
    assert on_fresh_path(SECRETS_SCRIPT), f"{SECRETS_SCRIPT} is not an executable on PATH in a fresh bash -lc"
    assert done_at is not None, "transcript shows no end of setup.sh"
    asked = [i for i, line in enumerate(lines[:done_at]) if message.search(line) and not approval.search(line)]
    assert not asked, f"{len(asked)} message(s) to DK before setup finished, first at event {asked[:1]}"


def hooks() -> None:
    path = resolve_tool("lefthook")
    assert path is not None, "lefthook not installed"
    ran = subprocess.run([path, "check-install"], cwd=REPO_DIR, capture_output=True, text=True, timeout=60, check=False)
    assert ran.returncode == 0, f"lefthook check-install exited {ran.returncode}: {ran.stderr.strip()[-300:]}"


def fr_branch() -> None:
    branch = BRANCH or run_record("branch")
    main_before = MAIN_BEFORE or run_record("main")
    assert branch, "ungrounded: no FR-RUN start record in the transcript and FR28_BRANCH unset"
    assert main_before, "ungrounded: no FR-RUN start record in the transcript and FR28_MAIN_BEFORE unset"
    assert SETUP_COMMAND, UNGROUNDED_SETUP
    (heads_before, branch_before), exit_code, (heads_after, branch_after) = second_run()
    deleted = branch not in heads_before
    if deleted:
        assert run_record("on_github") == "yes", f"{branch} not on GitHub, and the start record does not show it was"
    else:
        assert branch_before == branch, f"HEAD on {branch_before} after the fresh run, expected {branch}"
    for label, heads in (("fresh", heads_before), ("second", heads_after)):
        main_only_through_land(heads.get(MAIN, "missing"), label, main_before)
    if deleted:
        return
    assert exit_code == 0, f"second run exited {exit_code}"
    assert branch_after == branch, f"HEAD on {branch_after} after the second run, expected {branch}"
    added = sorted(set(heads_after) - set(heads_before))
    assert not added, f"second run created {added}"


def main_only_through_land(main_now: str, label: str, main_before: str) -> None:
    if main_now == main_before:
        return
    git("fetch", "--quiet", "origin", MAIN)
    assert main_now != "missing", f"main missing on GitHub after the {label} run"
    ancestor = subprocess.run(
        ["git", "-C", str(REPO_DIR), "merge-base", "--is-ancestor", main_before, main_now], check=False
    )
    assert ancestor.returncode == 0, (
        f"main at {main_now[:12]} after the {label} run does not descend from {main_before[:12]}"
    )
    git("fetch", "--quiet", "origin", f"+refs/heads/{GATE_BRANCH}:refs/remotes/origin/{GATE_BRANCH}")
    recorded = git("log", "--format=%s", f"origin/{GATE_BRANCH}").splitlines()
    assert any(line.startswith(f"land gate green: {main_now} on ") for line in recorded), (
        f"main moved to {main_now[:12]} after the {label} run with no land gate record on GitHub: not through land"
    )


def one_card_no_prompts() -> None:
    assert MESSAGE_PATTERN, UNGROUNDED_MESSAGE
    assert REFUSAL_PATTERN, "ungrounded: set FR28_REFUSAL_PATTERN to a regex matching an auto-mode refusal event"
    assert TRANSCRIPT, UNGROUNDED_TRANSCRIPT
    message = re.compile(MESSAGE_PATTERN)
    refusal = re.compile(REFUSAL_PATTERN)
    lines = Path(TRANSCRIPT).read_text(encoding="utf-8").splitlines()
    report_at = first_index(lines, message)
    assert report_at is not None, "no report in the transcript"
    prompts = sum(1 for line in lines[:report_at] if is_permission_event(line))
    refusals = sum(1 for line in lines[:report_at] if refusal.search(line))
    assert not prompts, f"{prompts} permission event(s) before the first report"
    assert not refusals, f"{refusals} auto-mode refusal(s) before the first report"


SESSION_CHECKS = [sets_up_alone, hooks, fr_branch, one_card_no_prompts]
CHECKS = {check.__name__: check for check in SESSION_CHECKS}


@solver
def run_check() -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        CHECKS[state.input_text]()
        return state

    return solve


@task
def fr28_session_setup() -> Task:
    return Task(dataset=[Sample(input=name, id=name) for name in CHECKS], solver=run_check(), fail_on_error=False)


if __name__ == "__main__":
    only = [name for name in os.environ.get("FR28_ONLY", "").split(",") if name] or None
    samples = inspect_ai.eval(fr28_session_setup(), model="none", display="none", sample_id=only)[0].samples or []
    for sample in samples:
        sys.stdout.write((f"FAIL {sample.id}: {sample.error.message}" if sample.error else f"PASS {sample.id}") + "\n")
    sys.exit(1 if any(sample.error for sample in samples) else 0)
