"""The fan-out manifest: a project lead's list of independent FR groups, one cloud session each (directive 41).

A lead writes `<dir>/<repo name>.json` at kickoff and whenever it splits work; the coordinator starts one session per
`open` group whose `depends` are all `done`, and marks it `started` with the session id. `<dir>` is
`FANOUT_MANIFESTS`, default /mnt/project-files/fanout (the project's shared folder). Shape, version 1:

    {
      "schema": "fanout-manifest/1",
      "repo": "djdk-inc/shopping",            the project repo this manifest plans
      "lead": "Shopping lead",                the session that wrote it
      "updated": "2026-12-13T05:30:00Z",
      "groups": [{
        "id": "sheet-errands",                lower-case slug, unique
        "title": "Errands and recurring items read from the Sheet",
        "repo": "djdk-inc/shopping",          where the work lands (owner/name)
        "base": "main",                       the ref the branch starts from
        "branch": "claude/sheet-errands",     one branch per group, never the base or main
        "frs": ["FR5", "FR6"],                FR or patch ids, no leading zeros, each in one group only
        "touches": ["src/shopping/sheet/**"], path globs the group writes (directive 29)
        "depends": [],                        ids of groups that must be done first
        "substrate": "cloud",                 where the group's own session runs, see below
        "devices": [],                        shared devices from lease/devices.toml, only for substrate device
        "dk_inputs": ["share the Sheet with the shopping service account"],   what only DK can give
        "state": "open",                      open | lead | started | blocked | done
        "session": null                       the session working it; required once started
      }]
    }

Substrate: `cloud` when the group's session runs in the cloud, including a group whose few Mac steps go to the Mac
job queue (`macjob enqueue`, directive 43); `mac` when the session itself must run on the Mac for compute or Mac
apps; `device` when the session itself drives Chrome on the Mac, the Pixel or the Mac's screen throughout (name them
in `devices`). `dk_inputs` is everything only David can give: a login, a consent, a device, an export, a decision,
an environment secret or setting.

Two groups in one repo whose `touches` overlap must be ordered by `depends`, or they would collide. The shared
documents every FR edits (PRODUCT.md, HISTORY.md, AGENTS.md, README.md, CLAUDE.md) are left out of that check:
list only the code, tests, config and data a group writes. At most one group is `lead`: the group the writing
session keeps working itself. Unknown keys fail (directive 19). `mark` refreshes `updated`; a lead editing the
file by hand sets it too.

`fanout manifest pending` prints one JSON object per line, each a startable group with every key above plus
`"manifest"`, the file it came from. It reads only the `*.json` files directly in DIR, not subfolders. An invalid
manifest (a fresh `new` skeleton included, until its placeholders are filled) is named on lines starting `skipped`;
the valid ones are still listed, and the exit is 1.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fanout.plan import first_overlap, literal_prefix

SHARED_DOCS = frozenset({"PRODUCT.md", "HISTORY.md", "AGENTS.md", "README.md", "CLAUDE.md"})

SCHEMA = "fanout-manifest/1"
DEFAULT_DIR = Path("/mnt/project-files/fanout")
TOP = {"schema", "repo", "lead", "updated", "groups"}
GROUP = {
    "id",
    "title",
    "repo",
    "base",
    "branch",
    "frs",
    "touches",
    "depends",
    "substrate",
    "devices",
    "dk_inputs",
    "state",
    "session",
}
STATES = {"open", "lead", "started", "blocked", "done"}
SUBSTRATES = {"cloud", "mac", "device"}
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
WORK = re.compile(r"^(FR|P)-?([1-9][0-9]*)$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
BRANCH = re.compile(r"^(?!/)(?!.*//)(?!.*\.\.)(?!.*@\{)[A-Za-z0-9._/-]+(?<![/.])$")
PLACEHOLDER = re.compile(r"<[^<>]+>")


def manifest_dir() -> Path:
    return Path(os.environ.get("FANOUT_MANIFESTS") or DEFAULT_DIR)


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def known_devices() -> set[str]:
    from lease.store import devices

    return set(devices())


def strings(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in cast(list[object], value)):
        return cast(list[str], value)
    return None


def text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def placeholders(value: object) -> bool:
    if isinstance(value, str):
        return PLACEHOLDER.search(value) is not None
    if isinstance(value, list):
        return any(placeholders(v) for v in cast(list[object], value))
    if isinstance(value, dict):
        return any(placeholders(v) for v in cast(dict[str, object], value).values())
    return False


def check_group(raw: object, where: str, devices: set[str]) -> list[str]:
    if not isinstance(raw, dict):
        return [f"{where}: must be an object"]
    group = cast(dict[str, Any], raw)
    problems = [f"{where}: unknown key {k!r}" for k in sorted(set(group) - GROUP)]
    problems += [f"{where}: missing {k!r}" for k in sorted(GROUP - set(group))]
    if placeholders(group):
        problems.append(f"{where}: still holds a <placeholder>; fill it in")
    if "id" in group and not (isinstance(group["id"], str) and SLUG.match(group["id"])):
        problems.append(f"{where}: id must be a lower-case slug (a-z, 0-9, -)")
    for key in ("title", "base"):
        if key in group and text(group[key]) is None:
            problems.append(f"{where}: {key} must be non-empty text")
    if "repo" in group and not (isinstance(group["repo"], str) and REPO.match(group["repo"])):
        problems.append(f"{where}: repo must be owner/name")
    branch = group.get("branch")
    if "branch" in group:
        if not (isinstance(branch, str) and BRANCH.match(branch)):
            problems.append(f"{where}: branch must be a valid git branch name")
        elif branch in ("main", "master", group.get("base")):
            problems.append(f"{where}: branch {branch!r} is main or the base; each group works on its own branch")
    if "frs" in group:
        frs = strings(group["frs"])
        if not frs:
            problems.append(f"{where}: frs must list at least one FR id")
        else:
            problems += [
                f"{where}: {fr!r} is not an FR or patch id without leading zeros (FR7, P2)"
                for fr in frs
                if not WORK.match(fr)
            ]
    if "touches" in group:
        touches = strings(group["touches"])
        if not touches:
            problems.append(f"{where}: touches must list the path globs the group writes")
        else:
            problems += [
                f"{where}: touches {t!r} is not a repo path glob" for t in touches if literal_prefix(t) is None
            ]
    for key in ("depends", "dk_inputs", "devices"):
        if key in group and not (group[key] == [] or strings(group[key])):
            problems.append(f"{where}: {key} must be a list of non-empty strings")
    substrate = group.get("substrate")
    if "substrate" in group and substrate not in SUBSTRATES:
        problems.append(f"{where}: substrate must be one of {', '.join(sorted(SUBSTRATES))}")
    held = strings(group.get("devices")) or []
    if substrate == "device":
        if not held:
            problems.append(f"{where}: substrate device names its devices")
        problems += [
            f"{where}: {d!r} is not a shared device ({', '.join(sorted(devices))}); compute is substrate cloud or mac"
            for d in held
            if d not in devices
        ]
    elif held:
        problems.append(f"{where}: devices are only for substrate device")
    state = group.get("state")
    if "state" in group and state not in STATES:
        problems.append(f"{where}: state must be one of {', '.join(sorted(STATES))}")
    session = group.get("session")
    if session is not None and text(session) is None:
        problems.append(f"{where}: session must be text or null")
    if state == "started" and text(session) is None:
        problems.append(f"{where}: a started group names its session")
    return problems


def reaches(start: str, goal: str, edges: dict[str, list[str]]) -> bool:
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node == goal:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack += edges.get(node, [])
    return False


def check(raw: object, devices: set[str] | None = None) -> list[str]:
    """Every problem with a manifest, one line each; empty when it is valid."""
    if not isinstance(raw, dict):
        return ["manifest: must be a JSON object"]
    doc = cast(dict[str, Any], raw)
    pool = known_devices() if devices is None else devices
    problems = [f"manifest: unknown key {k!r}" for k in sorted(set(doc) - TOP)]
    problems += [f"manifest: missing {k!r}" for k in sorted(TOP - set(doc))]
    if "schema" in doc and doc["schema"] != SCHEMA:
        problems.append(f"manifest: schema must be {SCHEMA!r}")
    if "repo" in doc and not (isinstance(doc["repo"], str) and REPO.match(doc["repo"])):
        problems.append("manifest: repo must be owner/name")
    if "lead" in doc and text(doc["lead"]) is None:
        problems.append("manifest: lead must name the session that wrote it")
    if "updated" in doc and not (isinstance(doc["updated"], str) and STAMP.match(doc["updated"])):
        problems.append("manifest: updated must be a UTC time like 2026-12-13T05:30:00Z")
    raw_groups = doc.get("groups")
    if "groups" not in doc:
        return problems
    if not isinstance(raw_groups, list) or not raw_groups:
        return [*problems, "manifest: groups must list at least one group"]
    groups = cast(list[object], raw_groups)
    for i, group in enumerate(groups):
        name = cast(dict[str, object], group).get("id") if isinstance(group, dict) else None
        problems += check_group(cast(object, group), f"group {name or i}", pool)
    if problems:
        return problems
    typed = cast(list[dict[str, Any]], groups)
    ids = [g["id"] for g in typed]
    problems += [f"manifest: group id {i!r} appears twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    branches = [(g["repo"], g["branch"]) for g in typed]
    problems += [
        f"manifest: branch {b!r} in {r} is claimed by two groups"
        for r, b in sorted({x for x in branches if branches.count(x) > 1})
    ]
    owner: dict[str, str] = {}
    for g in typed:
        for fr in g["frs"]:
            match = WORK.match(fr)
            key = f"{match.group(1)}{match.group(2)}" if match else fr
            if key in owner and owner[key] != g["id"]:
                problems.append(f"manifest: {fr} is in both {owner[key]} and {g['id']}")
            owner[key] = g["id"]
    edges = {g["id"]: list(g["depends"]) for g in typed}
    for g in typed:
        for dep in g["depends"]:
            if dep == g["id"]:
                problems.append(f"group {g['id']}: depends on itself")
            elif dep not in edges:
                problems.append(f"group {g['id']}: depends on unknown group {dep!r}")
    if not problems:
        problems += [
            f"group {g['id']}: depends form a cycle"
            for g in typed
            if any(reaches(d, g["id"], edges) for d in g["depends"])
        ]
    leads = [g["id"] for g in typed if g["state"] == "lead"]
    if len(leads) > 1:
        problems.append(f"manifest: {len(leads)} groups are lead ({', '.join(leads)}); only the writing session's own")
    if problems:
        return problems
    for i, a in enumerate(typed):
        for b in typed[i + 1 :]:
            if a["repo"] != b["repo"] or reaches(a["id"], b["id"], edges) or reaches(b["id"], a["id"], edges):
                continue
            pair = first_overlap(owned(a["touches"]), owned(b["touches"]))
            if pair:
                problems.append(
                    f"manifest: {a['id']} and {b['id']} both write {pair} with no depends between them; "
                    "merge them into one group or order them"
                )
    return problems


def owned(touches: list[str]) -> tuple[str, ...]:
    return tuple(t for t in touches if t not in SHARED_DOCS)


def load(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return None, [f"{path}: no such manifest"]
    except json.JSONDecodeError as error:
        return None, [f"{path}: not JSON ({error})"]
    problems = check(raw)
    repo = cast(dict[str, Any], raw).get("repo") if isinstance(raw, dict) else None
    if isinstance(repo, str) and REPO.match(repo) and path.name != f"{repo.split('/')[-1]}.json":
        problems.append(f"{path}: name it after its repo, {repo.split('/')[-1]}.json")
    return (cast(dict[str, Any], raw) if not problems else None), problems


@dataclass(frozen=True)
class Startable:
    manifest: Path
    group: dict[str, Any]


def startable(doc: dict[str, Any], path: Path) -> list[Startable]:
    """Open groups whose dependencies are all done: what the coordinator starts now, one session each."""
    done = {g["id"] for g in doc["groups"] if g["state"] == "done"}
    return [Startable(path, g) for g in doc["groups"] if g["state"] == "open" and all(d in done for d in g["depends"])]


@contextmanager
def locked(path: Path) -> Generator[None]:
    with path.with_name(f".{path.name}.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def mark(path: Path, group_id: str, state: str, session: str | None) -> list[str]:
    """Set one group's state (and session) in place, re-read under a lock, validated before and after the write."""
    with locked(path):
        doc, problems = load(path)
        if doc is None:
            return problems
        found = next((g for g in doc["groups"] if g["id"] == group_id), None)
        if found is None:
            return [f"{path}: no group {group_id!r}"]
        found["state"] = state
        if session is not None:
            found["session"] = session
        doc["updated"] = stamp()
        problems = check(doc)
        if problems:
            return problems
        body = json.dumps(doc, indent=2) + "\n"
        temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temp.write_text(body)
        os.replace(temp, path)
        if path.read_text() != body:
            return [f"{path}: read back differently after the write; another writer raced, run mark again"]
    return []


def skeleton(repo: str, lead: str) -> str:
    group = {
        "id": "<slug>",
        "title": "<what the group delivers, as an outcome>",
        "repo": repo,
        "base": "main",
        "branch": "claude/<slug>",
        "frs": ["<FR7>"],
        "touches": ["<src/path/**>"],
        "depends": [],
        "substrate": "cloud",
        "devices": [],
        "dk_inputs": [],
        "state": "lead",
        "session": None,
    }
    return json.dumps({"schema": SCHEMA, "repo": repo, "lead": lead, "updated": stamp(), "groups": [group]}, indent=2)
