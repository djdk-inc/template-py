"""A Mac job: what a cloud session asks a Mac worker to run, and what the worker answers (directive 43).

The job file is `.macjobs/<id>.json` in the job's own repo, committed on the requester's branch:

    {
      "schema": "macjob/1",
      "id": "20261213t053000z-walmart-cart-3f9a",   lower-case slug, the file's name
      "repo": "djdk-inc/shopping",                  must be the repo the file is in
      "ref": "claude/walmart",                      must be the branch the file is on
      "device": "chrome",                           a shared device (lease/devices.toml) or "compute"
      "entry": "walmart-cart",                      a command named in main's macjobs.toml ...
      "args": ["--dry-run"],                        ... with these extra arguments
      "prompt": null,                               ... or a Claude prompt instead of an entry
      "requested_by": "Shopping walmart session",
      "requested_at": "2026-12-13T05:30:00Z",
      "timeout": 1800                               seconds, 60 to 14400
    }

The repo's `macjobs.toml` on main names the commands a job may run and the devices each may use:

    [entry.walmart-cart]
    command = ["uv", "run", "--frozen", "python", "-m", "shopping", "walmart", "cart"]
    devices = ["chrome"]

The worker reads it from origin/main, never from the job's branch, so a job cannot add a command or a device. The
answer is a git note on the commit that added the job file, under refs/notes/macjobs: state (running, done,
refused), exit code, times, worker and the last lines of output.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import Any, cast

SCHEMA = "macjob/1"
COMPUTE = "compute"
FIELDS = {"schema", "id", "repo", "ref", "device", "entry", "args", "prompt", "requested_by", "requested_at", "timeout"}
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{2,80}$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
FOLDER = ".macjobs"
CONFIG = "macjobs.toml"
NOTES = "refs/notes/macjobs"
MIN_TIMEOUT, MAX_TIMEOUT = 60, 14400


@dataclass(frozen=True)
class Job:
    id: str
    repo: str
    ref: str
    device: str
    entry: str | None
    args: tuple[str, ...]
    prompt: str | None
    requested_by: str
    requested_at: str
    timeout: int


@dataclass(frozen=True)
class Entry:
    command: tuple[str, ...]
    devices: tuple[str, ...]


def parse(raw: object, devices: set[str]) -> tuple[Job | None, list[str]]:
    if not isinstance(raw, dict):
        return None, ["job: must be a JSON object"]
    doc = cast(dict[str, Any], raw)
    problems = [f"job: unknown key {k!r}" for k in sorted(set(doc) - FIELDS)]
    problems += [f"job: missing {k!r}" for k in sorted(FIELDS - set(doc))]
    if problems:
        return None, problems
    if doc["schema"] != SCHEMA:
        problems.append(f"job: schema must be {SCHEMA!r}")
    if not (isinstance(doc["id"], str) and SLUG.match(doc["id"])):
        problems.append("job: id must be a lower-case slug of 3 to 81 characters")
    if not (isinstance(doc["repo"], str) and REPO.match(doc["repo"])):
        problems.append("job: repo must be owner/name")
    if not (isinstance(doc["ref"], str) and doc["ref"].strip()) or doc["ref"] in ("main", "master"):
        problems.append("job: ref must be the requester's own branch, never main")
    if doc["device"] != COMPUTE and doc["device"] not in devices:
        problems.append(f"job: device must be {COMPUTE!r} or a shared device ({', '.join(sorted(devices))})")
    entry, prompt = doc["entry"], doc["prompt"]
    if (entry is None) == (prompt is None):
        problems.append("job: give exactly one of entry or prompt")
    if entry is not None and not (isinstance(entry, str) and SLUG.match(entry)):
        problems.append("job: entry must name a macjobs.toml entry")
    if prompt is not None and not (isinstance(prompt, str) and prompt.strip()):
        problems.append("job: prompt must be non-empty text")
    args = doc["args"]
    if not (isinstance(args, list) and all(isinstance(a, str) for a in cast(list[object], args))):
        problems.append("job: args must be a list of strings")
    elif prompt is not None and args:
        problems.append("job: a prompt job takes no args")
    if not (isinstance(doc["requested_by"], str) and doc["requested_by"].strip()):
        problems.append("job: requested_by must name the requesting session")
    if not (isinstance(doc["requested_at"], str) and STAMP.match(doc["requested_at"])):
        problems.append("job: requested_at must be a UTC time like 2026-12-13T05:30:00Z")
    timeout = doc["timeout"]
    if not (isinstance(timeout, int) and not isinstance(timeout, bool) and MIN_TIMEOUT <= timeout <= MAX_TIMEOUT):
        problems.append(f"job: timeout must be whole seconds from {MIN_TIMEOUT} to {MAX_TIMEOUT}")
    if problems:
        return None, problems
    return (
        Job(
            doc["id"],
            doc["repo"],
            doc["ref"],
            doc["device"],
            entry,
            tuple(cast(list[str], args)),
            prompt,
            doc["requested_by"],
            doc["requested_at"],
            timeout,
        ),
        [],
    )


def entries(text: str) -> tuple[dict[str, Entry], list[str]]:
    try:
        table = tomllib.loads(text).get("entry", {})
    except tomllib.TOMLDecodeError as error:
        return {}, [f"{CONFIG}: not TOML ({error})"]
    found: dict[str, Entry] = {}
    problems: list[str] = []
    for name, raw in cast(dict[str, Any], table).items():
        entry = cast(dict[str, object], raw)
        command, devices = entry.get("command"), entry.get("devices")
        if not (
            isinstance(command, list) and command and all(isinstance(c, str) and c for c in cast(list[object], command))
        ):
            problems.append(f"{CONFIG}: entry {name} needs a command list")
            continue
        if not (isinstance(devices, list) and devices and all(isinstance(d, str) for d in cast(list[object], devices))):
            problems.append(f"{CONFIG}: entry {name} needs the devices it may use")
            continue
        found[name] = Entry(tuple(cast(list[str], command)), tuple(cast(list[str], devices)))
    return found, problems
