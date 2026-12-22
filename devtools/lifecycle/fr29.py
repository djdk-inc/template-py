import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import inspect_ai
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.solver import Generate, Solver, TaskState, solver

OWNER = "djdk-inc"

TRANSCRIPT = os.environ.get("FR29_TRANSCRIPT") or os.environ.get("FR_RUN_TRANSCRIPT", "")
SUCCESS_TRANSCRIPT = os.environ.get("FR29_SUCCESS_TRANSCRIPT", TRANSCRIPT)
REPO = os.environ.get("FR29_REPO") or os.environ.get("FR_REPO", "")
REFUSAL_PATTERN = os.environ.get("FR29_REFUSAL_PATTERN", "denied by the Claude Code auto mode classifier")
EVAL_PASS_PATTERN = os.environ.get("FR29_EVAL_PASS_PATTERN", "")
DONE_PATTERN = os.environ.get("FR29_DONE_PATTERN", "")
DUET_MESSAGE_PATTERN = os.environ.get("FR29_DUET_MESSAGE_PATTERN", "")

UNGROUNDED_TRANSCRIPT = (
    "ungrounded: set FR29_TRANSCRIPT to a JSONL of the throwaway FR session's events (claude-code-remote list_events)"
)
UNGROUNDED_DONE = "ungrounded: set FR29_DONE_PATTERN to a regex that marks the FR marked done"


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in cast(dict[str, Any], value).values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in cast(list[Any], value):
            yield from strings(item)


def load_events(path: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [cast(dict[str, Any], row) for row in rows]


def texts(events: list[dict[str, Any]]) -> list[str]:
    return ["\n".join(strings(event)) for event in events]


def where(events: list[dict[str, Any]], regex: re.Pattern[str]) -> list[int]:
    return [index for index, text in enumerate(texts(events)) if regex.search(text)]


def is_permission_request(event: dict[str, Any]) -> bool:
    data: dict[str, Any] = event.get("data", event)
    catchall: dict[str, Any] = data.get("internal_anthropic_catchall", {})
    if "permission_response" in (data.get("type"), catchall.get("type")):
        return True
    request = data.get("control_request")
    if not isinstance(request, dict):
        return False
    inner = request.get("internal_anthropic_catchall", request).get("request", {})
    return inner.get("subtype", "can_use_tool") == "can_use_tool"


def first_after(indices: list[int], after: int) -> int | None:
    return next((index for index in indices if index > after), None)


def gh_api(path: str) -> tuple[bool, Any]:
    ran = subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github+json", path],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert ran.returncode == 0 or "HTTP 404" in ran.stderr, f"gh api {path} failed: {ran.stderr.strip()[-300:]}"
    if ran.returncode:
        return False, None
    return True, json.loads(ran.stdout or "null")


def repo_path() -> str:
    return f"repos/{OWNER}/{REPO.split('/')[-1]}"


def pull_request(branch: str) -> dict[str, Any]:
    _, pulls = gh_api(f"{repo_path()}/pulls?head={OWNER}:{branch}&state=all&per_page=100")
    pulls = cast(list[dict[str, Any]], pulls or [])
    assert len(pulls) == 1, f"{len(pulls)} PRs for {branch} in {repo_path()}, expected 1"
    return pulls[0]


def pr_files(pr: dict[str, Any]) -> list[dict[str, Any]]:
    _, files = gh_api(f"{repo_path()}/pulls/{pr['number']}/files?per_page=100")
    return cast(list[dict[str, Any]], files or [])


def window(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts = where(events, re.compile(EVAL_PASS_PATTERN))
    assert starts, "the transcript never shows the outcome eval passing"
    ends = [index for index in where(events, re.compile(DONE_PATTERN)) if index > starts[0]]
    assert ends, "the transcript never shows the FR marked done after the eval passed"
    return events[starts[0] : ends[-1] + 1]


def no_prompts() -> None:
    assert TRANSCRIPT, UNGROUNDED_TRANSCRIPT
    assert EVAL_PASS_PATTERN, (
        "ungrounded: set FR29_EVAL_PASS_PATTERN to a regex that marks the FR's outcome eval passing (start of stage 2)"
    )
    assert DONE_PATTERN, UNGROUNDED_DONE
    assert REFUSAL_PATTERN, (
        "ungrounded: set FR29_REFUSAL_PATTERN to a regex that matches an auto-mode refusal in an exported event"
    )
    span = window(load_events(TRANSCRIPT))
    requests = sum(1 for event in span if is_permission_request(event))
    refused = len(where(span, re.compile(REFUSAL_PATTERN)))
    assert requests == 0 and refused == 0, (
        f"{requests} permission request(s) and {refused} auto-mode refusal(s), target 0"
    )


def quiet() -> None:
    assert SUCCESS_TRANSCRIPT, (
        "ungrounded: set FR29_SUCCESS_TRANSCRIPT (or FR29_TRANSCRIPT) to a JSONL of the success run's events"
    )
    assert DONE_PATTERN, UNGROUNDED_DONE
    assert DUET_MESSAGE_PATTERN, (
        "ungrounded: set FR29_DUET_MESSAGE_PATTERN to a regex that matches a message from the session to Claude Duet"
    )
    events = load_events(SUCCESS_TRANSCRIPT)
    assert where(events, re.compile(DONE_PATTERN)), "this run never reached done, so it is not the success run"
    messages = len(where(events, re.compile(DUET_MESSAGE_PATTERN)))
    assert messages == 0, f"{messages} message(s) to Claude Duet, target 0"


CHECKS = {check.__name__: check for check in (no_prompts, quiet)}


@solver
def run_check() -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        CHECKS[state.input_text]()
        return state

    return solve


@task
def fr29_merge_lifecycle() -> Task:
    return Task(dataset=[Sample(input=name, id=name) for name in CHECKS], solver=run_check(), fail_on_error=False)


if __name__ == "__main__":
    samples = inspect_ai.eval(fr29_merge_lifecycle(), model="none", display="none")[0].samples or []
    for sample in samples:
        sys.stdout.write((f"FAIL {sample.id}: {sample.error.message}" if sample.error else f"PASS {sample.id}") + "\n")
    sys.exit(1 if any(sample.error for sample in samples) else 0)
