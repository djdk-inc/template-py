import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import inspect_ai
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.solver import Generate, Solver, TaskState, solver

MAIN = "main"
WINDOW_SECONDS = 60

GATE_BRANCH = "land-gate"
BRANCH = os.environ.get("FR32_BRANCH") or os.environ.get("FR_BRANCH", "")
TRANSCRIPT = os.environ.get("FR32_TRANSCRIPT") or os.environ.get("FR_RUN_TRANSCRIPT", "")
REPO = os.environ.get("FR32_REPO") or os.environ.get("FR_REPO", "")
CHECKOUT = os.environ.get("FR32_CHECKOUT", os.getcwd())
COMMIT = re.compile(r"FR-RUN commit ([0-9a-f]{40}) on_origin=(yes|no) lag=(\d+|none)")
MAIN_LINE = re.compile(r"FR-RUN main local=([0-9a-f]{40}) origin=([0-9a-f]{40})")
START = re.compile(r"FR-RUN start branch=\S+ main=([0-9a-f]{40})")


def transcript_text() -> str:
    assert TRANSCRIPT, "ungrounded: no transcript: set FR_RUN_TRANSCRIPT to the real FR run's events as JSONL"
    return Path(TRANSCRIPT).read_text(encoding="utf-8")


def git(*args: str) -> str:
    ran = subprocess.run(["git", "-C", CHECKOUT, *args], capture_output=True, text=True, check=False, timeout=120)
    assert ran.returncode == 0, f"git {' '.join(args[:3])} failed: {ran.stderr.strip()[-300:]}"
    return ran.stdout.strip()


def gh_api(path: str) -> Any:
    ran = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False, timeout=120)
    if ran.returncode == 0:
        return json.loads(ran.stdout)
    assert "HTTP 404" in ran.stderr or "HTTP 422" in ran.stderr, f"gh api {path} failed: {ran.stderr.strip()[-300:]}"
    return None


def epoch(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp).timestamp())


def push_times(branch: str) -> list[tuple[int, str]]:
    rows = gh_api(f"repos/{REPO}/activity?ref=refs/heads/{branch}&per_page=100") or []
    pushes = cast(list[dict[str, str]], rows)
    return sorted((epoch(row["timestamp"]), row["after"]) for row in pushes if row["activity_type"] == "push")


def pushed_after(sha: str, pushes: list[tuple[int, str]]) -> int | None:
    for at, head in pushes:
        compared = gh_api(f"repos/{REPO}/compare/{sha}...{head}")
        if compared and cast(dict[str, str], compared)["status"] in ("ahead", "identical"):
            return at
    return None


def pushed_fast() -> None:
    commits = sorted(set(COMMIT.findall(transcript_text())))
    assert commits, (
        "ungrounded: no FR-RUN commit line in the transcript (scripts/fr_run.py cleanup, run before cleanup)"
    )
    assert REPO and BRANCH, "ungrounded: set FR_REPO and FR_BRANCH to the real FR run's repo and branch"
    pushes = push_times(BRANCH)
    assert pushes, f"GitHub records no push to {BRANCH}"
    missing: list[str] = []
    late: list[str] = []
    for sha, _, _ in commits:
        found = gh_api(f"repos/{REPO}/commits/{sha}")
        pushed = pushed_after(sha, pushes) if found else None
        if pushed is None:
            missing.append(sha[:12])
            continue
        lag = pushed - epoch(cast(dict[str, Any], found)["commit"]["committer"]["date"])
        if lag > WINDOW_SECONDS:
            late.append(f"{sha[:12]} lag={lag}")
    assert not missing, f"commits not on GitHub: {missing}"
    assert not late, f"commits not pushed within {WINDOW_SECONDS}s: {late}"


def gate_record(sha: str) -> bool:
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    if (common / "land" / "gate" / sha).is_file():
        return True
    git("fetch", "--quiet", "origin", f"+refs/heads/{GATE_BRANCH}:refs/remotes/origin/{GATE_BRANCH}")
    recorded = git("log", "--format=%s", f"origin/{GATE_BRANCH}").splitlines()
    return any(line.startswith(f"land gate green: {sha} on ") for line in recorded)


def main_untouched() -> None:
    text = transcript_text()
    starts, mains = START.findall(text), MAIN_LINE.findall(text)
    assert starts and mains, "ungrounded: the transcript has no FR-RUN start and main lines"
    local, origin = mains[-1]
    git("fetch", "--quiet", "origin", MAIN)
    ahead = subprocess.run(
        ["git", "-C", CHECKOUT, "merge-base", "--is-ancestor", local, origin], capture_output=True, check=False
    )
    assert ahead.returncode == 0, f"local main {local[:12]} never reached GitHub's main {origin[:12]} through land"
    assert origin == starts[0] or gate_record(origin), f"GitHub's main moved to {origin[:12]} with no land gate record"


def no_ci() -> None:
    assert REPO, "ungrounded: set FR_REPO to the real FR run's repo, owner/name"
    runs = gh_api(f"repos/{REPO}/actions/runs?per_page=100&event=push") or {}
    count = int(runs.get("total_count", 0))
    assert count == 0, f"{count} workflow run(s) started by a push on {REPO}"


CHECKS = {check.__name__: check for check in (pushed_fast, main_untouched, no_ci)}


@solver
def run_check() -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        CHECKS[state.input_text]()
        return state

    return solve


@task
def fr32_push_every_commit() -> Task:
    return Task(dataset=[Sample(input=name, id=name) for name in CHECKS], solver=run_check(), fail_on_error=False)


if __name__ == "__main__":
    samples = inspect_ai.eval(fr32_push_every_commit(), model="none", display="none")[0].samples or []
    for sample in samples:
        sys.stdout.write((f"FAIL {sample.id}: {sample.error.message}" if sample.error else f"PASS {sample.id}") + "\n")
    sys.exit(1 if any(sample.error for sample in samples) else 0)
