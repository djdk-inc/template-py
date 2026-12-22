import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

import inspect_ai
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.solver import Generate, Solver, TaskState, solver

INDEX = "PRODUCT/README.md"
PRODUCT_MD = "PRODUCT.md"
TREE_ROOTS = ("PRODUCT", PRODUCT_MD)
MAIN = "main"
PR_URL = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")

TEST_REPO = os.environ.get("FR30_TEST_REPO") or os.environ.get("FR_REPO", "")
FR_NUMBER = os.environ.get("FR30_FR") or "".join(re.findall(r"^work/fr-(\d+)-", os.environ.get("FR_BRANCH", "")))
RUN_BRANCH = os.environ.get("FR_BRANCH", "")
CHECKOUT = os.environ.get("FR30_CHECKOUT", "")
INTERMEDIATES = os.environ.get("FR30_INTERMEDIATES", "")
TREE_BEFORE = os.environ.get("FR30_TREE_BEFORE", "")
TRANSCRIPT = os.environ.get("FR30_TRANSCRIPT") or os.environ.get("FR_RUN_TRANSCRIPT", "")
MESSAGE_TO_DK = os.environ.get("FR30_MESSAGE_TO_DK", "")

CHECKOUT_UNGROUNDED = "ungrounded: set FR30_CHECKOUT to the path of the FR session's checkout of the test repo"
TEST_REPO_UNGROUNDED = "ungrounded: set FR30_TEST_REPO to owner/name of the test repo the throwaway FR runs in"
FR_UNGROUNDED = "ungrounded: set FR30_FR to the number of the throwaway FR in the test repo"


def git(*args: str) -> str:
    ran = subprocess.run(["git", "-C", CHECKOUT, *args], capture_output=True, text=True, check=False, timeout=120)
    assert ran.returncode == 0, f"git {' '.join(args[:3])} failed: {ran.stderr.strip()[-300:]}"
    return ran.stdout


def gh_api(path: str) -> dict[str, Any]:
    ran = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False, timeout=120)
    assert ran.returncode == 0, f"gh api {path} failed: {ran.stderr.strip()[-300:]}"
    return cast(dict[str, Any], json.loads(ran.stdout))


def origin_is_test_repo() -> None:
    url = git("remote", "get-url", "origin").strip().removesuffix(".git").removesuffix("/")
    assert url.endswith(f"github.com/{TEST_REPO}"), f"origin is {url}, not {TEST_REPO}"


def fetched_main() -> str:
    origin_is_test_repo()
    git("fetch", "--quiet", "origin", MAIN)
    return f"origin/{MAIN}"


def index_row(text: str, number: int) -> tuple[str, list[str]] | None:
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        if re.match(rf"^\|\s*\[FR{number}\]\(", line):
            return section, [cell.strip() for cell in line.strip().strip("|").split("|")]
    return None


def product_md_section(text: str, number: int) -> str | None:
    found = re.search(rf"^### FR-0*{number}:.*?(?=^### |\Z)", text, flags=re.MULTILINE | re.DOTALL)
    return found.group(0) if found else None


def pr_merged(cell: str) -> None:
    link = PR_URL.search(cell)
    assert link, f"no PR link in {cell[:120]!r}"
    owner, repo, number = link.groups()
    pull = gh_api(f"repos/{owner}/{repo}/pulls/{number}")
    assert pull.get("merged") is True, f"{link.group(0)} is not merged"


def product_tree(ref: str) -> set[str]:
    return {line for line in git("ls-tree", "-r", "--name-only", ref, "--", *TREE_ROOTS).splitlines() if line}


def transcript_events() -> list[dict[str, Any]]:
    lines = Path(TRANSCRIPT).read_text().splitlines()
    return [cast(dict[str, Any], json.loads(line)) for line in lines if line.strip()]


def messages_to_dk() -> list[str]:
    pattern = re.compile(MESSAGE_TO_DK)
    events = enumerate(transcript_events())
    return [str(event.get("id", index)) for index, event in events if pattern.search(json.dumps(event))]


def recorded_lines(kind: str) -> str:
    if not TRANSCRIPT:
        return ""
    pattern = re.compile(rf"FR-RUN {kind} ([^\\\"\n]+)")
    found = {m.group(1).strip() for line in Path(TRANSCRIPT).read_text().splitlines() for m in pattern.finditer(line)}
    if not found:
        return ""
    target = Path(tempfile.mkdtemp(prefix="fr30-")) / kind
    target.write_text("\n".join(sorted(found)) + "\n")
    return str(target)


def nothing_temporary_left() -> None:
    intermediates = INTERMEDIATES or recorded_lines("intermediate")
    assert CHECKOUT, CHECKOUT_UNGROUNDED
    assert TEST_REPO, TEST_REPO_UNGROUNDED
    assert FR_NUMBER, FR_UNGROUNDED
    assert intermediates, (
        "ungrounded: no FR-RUN intermediate line in the transcript (fr_run.py cleanup), FR30_INTERMEDIATES unset"
    )
    origin_is_test_repo()
    pattern = re.compile(rf"^{re.escape(RUN_BRANCH)}$" if RUN_BRANCH else rf"^work/fr-0*{int(FR_NUMBER)}(-|$)")
    heads = git("ls-remote", "--heads", "origin").splitlines()
    remote = [line.split("\t")[-1].removeprefix("refs/heads/") for line in heads]
    remote_hits = [name for name in remote if pattern.match(name)]
    assert not remote_hits, f"GitHub still has {remote_hits}"
    local = [line.strip().lstrip("*+ ").strip() for line in git("branch", "--list").splitlines()]
    local_hits = [name for name in local if pattern.match(name)]
    assert not local_hits, f"local branches {local_hits}"
    listing = git("worktree", "list", "--porcelain").splitlines()
    worktrees = [line for line in listing if line.startswith("worktree ")]
    branches = [line for line in listing if line.startswith("branch ")]
    assert len(worktrees) == 1 and branches == [f"branch refs/heads/{MAIN}"], (
        f"git worktree list shows {len(worktrees)} worktree(s) on {branches}"
    )
    recorded = [line.strip() for line in Path(intermediates).read_text().splitlines() if line.strip()]
    remaining = [path for path in recorded if Path(path).exists()]
    assert not remaining, f"{len(remaining)} intermediate(s) remain, first {remaining[:3]}"


def record_updated() -> None:
    assert CHECKOUT, CHECKOUT_UNGROUNDED
    assert TEST_REPO, TEST_REPO_UNGROUNDED
    assert FR_NUMBER, FR_UNGROUNDED
    ref = fetched_main()
    number = int(FR_NUMBER)
    places = 0
    row = index_row(git("show", f"{ref}:{INDEX}"), number)
    if row:
        places += 1
        section, cells = row
        assert section == "RESOLVED" and len(cells) >= 4 and cells[2] == "RESOLVED", (
            f"index row under {section!r} reads {cells[2:3]}"
        )
        pr_merged(cells[3])
    if PRODUCT_MD in git("ls-tree", "--name-only", ref).split():
        block = product_md_section(git("show", f"{ref}:{PRODUCT_MD}"), number)
        if block:
            places += 1
            status = re.search(r"^- \*\*Status:\*\*(.*)$", block, flags=re.MULTILINE)
            pr = re.search(r"^- \*\*PR:\*\*(.*)$", block, flags=re.MULTILINE)
            assert status and status.group(1).strip() in ("done", "RESOLVED"), (
                f"PRODUCT.md status reads {status.group(1).strip() if status else None!r}"
            )
            pr_merged(pr.group(1) if pr else "")
    assert places, f"FR{number} is in neither {INDEX} nor {PRODUCT_MD} on main"


def start_main() -> str:
    text = Path(TRANSCRIPT).read_text() if TRANSCRIPT else ""
    found = re.search(r"FR-RUN start branch=\S+ main=([0-9a-f]{40})", text)
    return found.group(1) if found else ""


def tree_before_run() -> set[str]:
    if TREE_BEFORE:
        return {line.strip() for line in Path(TREE_BEFORE).read_text().splitlines() if line.strip()}
    start = start_main()
    assert start, "ungrounded: no FR-RUN start line in the transcript and FR30_TREE_BEFORE unset"
    return product_tree(start)


def tree_intact() -> None:
    assert CHECKOUT, CHECKOUT_UNGROUNDED
    assert TEST_REPO, TEST_REPO_UNGROUNDED
    assert MESSAGE_TO_DK, (
        "ungrounded: set FR30_MESSAGE_TO_DK to a regex matching a transcript event that is a message to DK;"
        " its shape is unknown"
    )
    assert TRANSCRIPT, (
        "ungrounded: set FR30_TRANSCRIPT to a JSONL export of the FR session's events (claude-code-remote list_events)"
    )
    after = product_tree(fetched_main())
    before = tree_before_run()
    removed = sorted(before - after)
    assert not removed, f"{len(removed)} PRODUCT tree file(s) removed, first {removed[:5]}"
    messages = messages_to_dk()
    assert not messages, f"{len(messages)} message(s) to DK, first {messages[:3]}"


CHECKS = {check.__name__: check for check in (nothing_temporary_left, record_updated, tree_intact)}


@solver
def run_check() -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        CHECKS[state.input_text]()
        return state

    return solve


@task
def fr30_cleanup() -> Task:
    return Task(dataset=[Sample(input=name, id=name) for name in CHECKS], solver=run_check(), fail_on_error=False)


if __name__ == "__main__" and sys.argv[1:] == ["capture-tree"]:
    assert CHECKOUT, CHECKOUT_UNGROUNDED
    assert TEST_REPO, TEST_REPO_UNGROUNDED
    sys.stdout.write("".join(f"{path}\n" for path in sorted(product_tree(fetched_main()))))
elif __name__ == "__main__":
    samples = inspect_ai.eval(fr30_cleanup(), model="none", display="none")[0].samples or []
    for sample in samples:
        sys.stdout.write((f"FAIL {sample.id}: {sample.error.message}" if sample.error else f"PASS {sample.id}") + "\n")
    sys.exit(1 if any(sample.error for sample in samples) else 0)
