"""Git plumbing for the Mac job queue: jobs found on branches, answers kept as notes (directive 43)."""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from macjob.job import FOLDER, NOTES


class GitFailed(Exception):
    pass


def git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise GitFailed(f"git {' '.join(args)}: {done.stderr.strip() or done.stdout.strip()}")
    return done


@dataclass(frozen=True)
class Found:
    branch: str
    path: str
    commit: str
    text: str


def fetch(clone: Path) -> None:
    git(["fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/remotes/origin/*"], clone)
    fetch_notes(clone)


def fetch_notes(clone: Path) -> None:
    has = git(["ls-remote", "origin", NOTES], clone).stdout.strip()
    if has:
        git(["fetch", "--quiet", "origin", f"+{NOTES}:{NOTES}"], clone)


def found(clone: Path) -> list[Found]:
    refs = git(["for-each-ref", "--format=%(refname:strip=3)", "refs/remotes/origin"], clone).stdout.split()
    out: list[Found] = []
    for branch in sorted(refs):
        if branch in ("HEAD", "main", "master"):
            continue
        ref = f"refs/remotes/origin/{branch}"
        names = git(["ls-tree", "--name-only", f"{ref}:{FOLDER}"], clone, check=False).stdout.split()
        for name in names:
            if not name.endswith(".json"):
                continue
            path = f"{FOLDER}/{name}"
            commit = git(["log", "-1", "--format=%H", "--diff-filter=A", ref, "--", path], clone).stdout.strip()
            text = git(["show", f"{ref}:{path}"], clone).stdout
            if commit:
                out.append(Found(branch, path, commit, text))
    return out


def note(clone: Path, commit: str) -> dict[str, Any] | None:
    shown = git(["notes", f"--ref={NOTES}", "show", commit], clone, check=False)
    if shown.returncode != 0:
        return None
    try:
        return cast(dict[str, Any], json.loads(shown.stdout))
    except json.JSONDecodeError:
        return {"state": "unreadable", "text": shown.stdout[:200]}


def put(clone: Path, commit: str, answer: dict[str, Any], expect: str | None) -> bool:
    """Write the answer note and push it. False when another worker's note for this job won the race.

    `expect` is the state this worker last saw (None: no note). The push is a fast-forward of refs/notes/macjobs, so
    two workers cannot both win: the loser refetches, sees the other note, and backs off. Each attempt stamps a fresh
    nonce, because two identical notes on one parent in one second make one identical commit and both pushes would
    succeed; the win is read back from origin, not taken from the push.
    """
    for _ in range(6):
        current = note(clone, commit)
        if (current or {}).get("state") != expect:
            return False
        stamped = {**answer, "nonce": uuid.uuid4().hex}
        git(["notes", f"--ref={NOTES}", "add", "-f", "-m", json.dumps(stamped, sort_keys=True), commit], clone)
        pushed = git(["push", "--quiet", "origin", f"{NOTES}:{NOTES}"], clone, check=False)
        fetch_notes(clone)
        if pushed.returncode == 0:
            return note(clone, commit) == stamped
    raise GitFailed(f"could not push {NOTES} after 6 tries")
