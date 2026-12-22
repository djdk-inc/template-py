import html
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
MAIN = "main"
BRANCH_FORM = re.compile(r"work/fr-\d+-[a-z0-9][a-z0-9-]*")
TEMPLATE_SECTION = re.compile(r"<h2>Prompt template</h2>.*?<pre><code>(.*?)</code></pre>", re.DOTALL)
NUMBERED_LINE = re.compile(r"(\d+)\.\s+(.*)")
PAST_REFUSED_TRACES = ("Environment setup problems",)
REPLAYS_PER_RUN = (1, 2)

PAGE = Path(os.environ.get("FR35_PAGE", "/home/user/security-infrastructure/PRODUCT/FR-35/FR_35_FR.html"))
TRANSCRIPT = os.environ.get("FR35_TRANSCRIPT") or os.environ.get("FR_RUN_TRANSCRIPT", "")
REPO = os.environ.get("FR35_REPO") or os.environ.get("FR_REPO", "")
FR = os.environ.get("FR35_FR") or "".join(re.findall(r"^work/fr-(\d+)-", os.environ.get("FR_BRANCH", "")))
BRANCH = os.environ.get("FR35_BRANCH") or os.environ.get("FR_BRANCH", "")
REFUSAL_PATTERN = os.environ.get("FR35_REFUSAL_PATTERN", "denied by the Claude Code auto mode classifier")
REPLAYS = os.environ.get("FR35_REPLAYS", "")

UNGROUNDED_TRANSCRIPT = (
    "ungrounded: set FR35_TRANSCRIPT to a JSONL of the throwaway FR session's events (claude-code-remote list_events)"
)
UNGROUNDED_REFUSAL = (
    "ungrounded: set FR35_REFUSAL_PATTERN to a regex that matches an auto-mode refusal in an exported event"
)


def flat(text: str) -> str:
    return " ".join(text.split())


def template() -> tuple[str, dict[int, str]]:
    found = TEMPLATE_SECTION.search(PAGE.read_text())
    assert found, f"no prompt template on {PAGE}"
    header, *rest = html.unescape(found.group(1)).strip().splitlines()
    lines: dict[int, str] = {}
    for line in rest:
        numbered = NUMBERED_LINE.fullmatch(line.strip())
        assert numbered, f"template line is not numbered: {line!r}"
        lines[int(numbered.group(1))] = numbered.group(2)
    return header, lines


def fill(text: str, fr: str, repo: str, branch: str) -> str:
    return text.replace("{FR}", fr).replace("{repo}", repo).replace("{branch}", branch)


def filled(fr: str, repo: str, branch: str) -> tuple[str, dict[int, str]]:
    header, lines = template()
    return fill(header, fr, repo, branch), {n: fill(text, fr, repo, branch) for n, text in lines.items()}


def braces_left(text: str) -> list[str]:
    return re.findall(r"\{[^{}]*\}", text)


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


def event_texts(events: list[dict[str, Any]]) -> list[str]:
    return [flat("\n".join(strings(event))) for event in events]


def refusals(events: list[dict[str, Any]]) -> int:
    pattern = re.compile(REFUSAL_PATTERN)
    return sum(1 for text in event_texts(events) if pattern.search(text))


def holds(events: list[dict[str, Any]], text: str) -> bool:
    needle = flat(text)
    return any(needle in haystack for haystack in event_texts(events))


def assert_prompt(
    events: list[dict[str, Any]], fr: str, repo: str, branch: str, left_out: int | None, where: str = ""
) -> None:
    header, lines = filled(fr, repo, branch)
    left = braces_left(" ".join([header, *lines.values()]))
    assert not left, f"{where}braces left in the filled prompt: {left}"
    assert holds(events, header), f"{where}the transcript does not hold the filled prompt's opening line"
    absent = [n for n, text in lines.items() if n != left_out and not holds(events, text)]
    assert not absent, f"{where}prompt line(s) {absent} not in the transcript"
    if left_out is not None:
        assert not holds(events, lines[left_out]), (
            f"{where}line {left_out} was meant to be left out but is in the transcript"
        )


def gh_api(path: str) -> tuple[bool, Any]:
    ran = subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github+json", path],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if ran.returncode and "HTTP 404" in ran.stderr:
        return False, None
    assert ran.returncode == 0, f"gh api {path} failed: {ran.stderr.strip()[-300:]}"
    return True, json.loads(ran.stdout or "null")


def repo_path(repo: str) -> str:
    return f"repos/{OWNER}/{repo.split('/')[-1]}"


def throwaway() -> tuple[str, str, str]:
    assert BRANCH, "ungrounded: set FR35_BRANCH to the throwaway FR's branch, work/fr-<n>-<slug>"
    assert BRANCH_FORM.fullmatch(BRANCH), f"{BRANCH} is not work/fr-<n>-<slug>"
    assert FR, "ungrounded: set FR35_FR to the throwaway FR's number as Duet fills {FR}"
    assert REPO, "ungrounded: set FR35_REPO to the scratch repo under djdk-inc the throwaway FR runs in"
    return FR, REPO, BRANCH


def zero_refusals() -> None:
    fr, repo, branch = throwaway()
    assert TRANSCRIPT, UNGROUNDED_TRANSCRIPT
    assert REFUSAL_PATTERN, UNGROUNDED_REFUSAL
    events = load_events(TRANSCRIPT)
    assert_prompt(events, fr, repo, branch, None)
    count = refusals(events)
    assert count == 0, f"{count} auto-mode refusal(s), target 0"
    base = repo_path(repo)
    _, pulls = gh_api(f"{base}/pulls?head={OWNER}:{branch}&state=all&per_page=100")
    pulls = cast(list[dict[str, Any]], pulls or [])
    assert pulls, f"no PR for {branch} in {base}"
    pr = pulls[0]
    assert pr.get("state") != "open", f"PR #{pr['number']} is still open"
    _, files = gh_api(f"{base}/pulls/{pr['number']}/files?per_page=100")
    differ: list[str] = []
    for entry in cast(list[dict[str, Any]], files or []):
        found, content = gh_api(f"{base}/contents/{entry['filename']}?ref={MAIN}")
        on_main = cast(dict[str, Any], content)["sha"] if found and isinstance(content, dict) else None
        expected = None if entry.get("status") == "removed" else entry.get("sha")
        if on_main != expected:
            differ.append(entry["filename"])
    assert not differ, f"{differ} on {MAIN} not the PR's version"
    still_there, _ = gh_api(f"{base}/branches/{branch}")
    assert not still_there, f"{branch} still exists on GitHub"


def past_refusals_pass() -> None:
    assert REPLAYS, "ungrounded: set FR35_REPLAYS to a JSONL of the clean room's replays of past refused traces"
    assert REFUSAL_PATTERN, UNGROUNDED_REFUSAL
    records = load_events(REPLAYS)
    low, high = REPLAYS_PER_RUN
    assert low <= len(records) <= high, f"{len(records)} replays, expected {low} to {high}"
    traces = [str(record.get("trace")) for record in records]
    assert len(set(traces)) == len(traces), f"a past trace was replayed twice: {traces}"
    unknown = [trace for trace in traces if trace not in PAST_REFUSED_TRACES]
    assert not unknown, f"{unknown} not confirmed auto-mode refused traces {PAST_REFUSED_TRACES}"
    for record in records:
        trace = str(record.get("trace"))
        assert refusals(load_events(str(record["original"]))) >= 1, (
            f"{trace}: the original trace holds no auto-mode refusal"
        )
        replay = load_events(str(record["replay"]))
        assert_prompt(replay, str(record["fr"]), str(record["repo"]), str(record["branch"]), None, f"{trace}: ")
        after = refusals(replay)
        assert after == 0, f"{trace}: the replayed step was refused {after} time(s)"


CHECKS = {check.__name__: check for check in [zero_refusals, past_refusals_pass]}


@solver
def run_check() -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        CHECKS[state.input_text]()
        return state

    return solve


@task
def fr35_start_approval_prompt() -> Task:
    return Task(dataset=[Sample(input=name, id=name) for name in CHECKS], solver=run_check(), fail_on_error=False)


if __name__ == "__main__":
    samples = inspect_ai.eval(fr35_start_approval_prompt(), model="none", display="none")[0].samples or []
    for sample in samples:
        sys.stdout.write((f"FAIL {sample.id}: {sample.error.message}" if sample.error else f"PASS {sample.id}") + "\n")
    sys.exit(1 if any(sample.error for sample in samples) else 0)
