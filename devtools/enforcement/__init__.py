"""Enforcement registry check (directives 11, 19, README "How to use this repo").

Every bullet in directives/*.md has one entry in directives/enforcement.toml:
enforced (by its enforcers, with the gap still prose named), pending (enforcer being built) or judgment (with a reason).

A bullet's id is <directive number>-<first words>-<sha256 of its text, 6 hex>, so the prose never carries ids.
Rewording a bullet changes its id: the old entry turns orphan and the new bullet unregistered, and the gate stays
red until the entry is renamed to the new id (the check prints the likely pair), so a reworded rule is
re-classified, never carried over silently.

An enforcer is <repo>:<path>[#needle]. repo "development" is this repo, checked in its tree. Any other repo is
checked on origin/main of the sibling checkout <workspace>/<repo> (no fetch, no network); with no such checkout it
is reported unchecked, never passed. A needle must appear in the file.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

REGISTRY = Path("directives/enforcement.toml")
DIRECTIVES = Path("directives")
THIS_REPO = "development"
STATUSES = ("enforced", "pending", "judgment")
ENTRY_KEYS: dict[str, set[str]] = {
    "enforced": {"status", "by", "gap"},
    "pending": {"status", "by"},
    "judgment": {"status", "reason"},
}
TOP_KEYS = {"deferred", "bullet"}
ITEM = re.compile(r"^(\s*)(?:[-*]|(\d+)\.)\s+(.*)$")
FENCE = re.compile(r"^\s*(```|~~~)")
SLUG_WORDS = 4


@dataclass(frozen=True)
class Bullet:
    id: str
    directive: str
    path: Path
    line: int
    text: str


@dataclass(frozen=True)
class Report:
    fails: list[str]
    notes: list[str]
    coverage: str

    @property
    def ok(self) -> bool:
        return not self.fails


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _plain(text: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return " ".join(text.split())


def bullet_id(directive: str, text: str) -> str:
    plain = _plain(text)
    words = re.findall(r"[a-z0-9]+", plain.lower())[:SLUG_WORDS]
    digest = hashlib.sha256(plain.encode()).hexdigest()[:6]
    return "-".join([directive, *words, digest])


def parse_bullets(path: Path) -> list[Bullet]:
    directive = path.name.split("-", 1)[0]
    lines = path.read_text().splitlines()
    bullets: list[Bullet] = []
    in_fence = False
    current: tuple[int, int, list[str]] | None = None
    in_paragraph = False

    def close() -> None:
        if current is not None:
            start, _, body = current
            text = "\n".join(body)
            bullets.append(Bullet(bullet_id(directive, text), directive, path, start, _plain(text)))

    for number, line in enumerate(lines, 1):
        if in_fence:
            if FENCE.match(line):
                in_fence = False
            if current is not None:
                current[2].append(line)
            continue
        item = ITEM.match(line)
        if item and not (in_paragraph and item.group(2) not in (None, "1")):
            close()
            current = (number, _indent(line), [item.group(3)])
            in_paragraph = False
            continue
        if current is not None and line.strip() and _indent(line) <= current[1]:
            close()
            current = None
        in_paragraph = current is None and bool(line.strip()) and not line.lstrip().startswith("#")
        if FENCE.match(line):
            in_fence = True
        if current is not None:
            current[2].append(line)
    close()
    return bullets


def all_bullets(root: Path) -> list[Bullet]:
    return [b for path in sorted((root / DIRECTIVES).glob("[0-9]*.md")) for b in parse_bullets(path)]


@dataclass(frozen=True)
class Enforcer:
    repo: str
    path: str
    needle: str


def parse_enforcer(spec: str) -> Enforcer | None:
    match = re.fullmatch(r"([A-Za-z0-9_.-]+):([^#]+)(?:#(.+))?", spec)
    if match is None:
        return None
    return Enforcer(match.group(1), match.group(2), match.group(3) or "")


class Siblings:
    """Sibling checkouts read on their local origin/main: one rev-parse and one `git cat-file --batch` per repo."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self._main: dict[str, str] = {}
        self._files: dict[tuple[str, str], str | None] = {}

    def unchecked(self, repo: str) -> str:
        if repo not in self._main:
            repo_dir = self.workspace / repo
            if not (repo_dir / ".git").exists():
                self._main[repo] = f"no checkout at {repo_dir}"
            else:
                has_main = subprocess.run(
                    ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", "origin/main"],
                    capture_output=True,
                    check=False,
                )
                self._main[repo] = "" if has_main.returncode == 0 else f"no origin/main in {repo_dir}"
        return self._main[repo]

    def load(self, repo: str, paths: set[str]) -> None:
        wanted = sorted(p for p in paths if (repo, p) not in self._files)
        if not wanted or self.unchecked(repo):
            return
        batch = subprocess.run(
            ["git", "-C", str(self.workspace / repo), "cat-file", "--batch"],
            input="".join(f"origin/main:{p}\n" for p in wanted).encode(),
            capture_output=True,
            check=True,
        ).stdout
        offset = 0
        for path in wanted:
            end = batch.index(b"\n", offset)
            header = batch[offset:end].decode().split()
            offset = end + 1
            if header[-1] == "missing" or len(header) != 3:
                self._files[(repo, path)] = None
                continue
            size = int(header[2])
            body = batch[offset : offset + size]
            offset += size + 1
            self._files[(repo, path)] = body.decode(errors="replace") if header[1] == "blob" else ""

    def text(self, repo: str, path: str) -> str | None:
        self.load(repo, {path})
        return self._files[(repo, path)]


def check_enforcer(root: Path, siblings: Siblings, enforcer: Enforcer) -> tuple[bool | None, str]:
    """True present, False missing (a fail), None unchecked; with the reason."""
    if enforcer.repo == THIS_REPO:
        target = root / enforcer.path
        if not target.exists():
            return False, f"no {enforcer.path} in this repo"
        text = target.read_text() if target.is_file() else ""
    else:
        why = siblings.unchecked(enforcer.repo)
        if why:
            return None, why
        found = siblings.text(enforcer.repo, enforcer.path)
        if found is None:
            return False, f"no {enforcer.path} on {enforcer.repo} origin/main (fetch it if stale)"
        text = found
    if enforcer.needle and enforcer.needle not in text:
        return False, f"{enforcer.path} does not contain {enforcer.needle!r}"
    return True, ""


def _entry_errors(key: str, entry: Any) -> list[str]:
    if not isinstance(entry, dict):
        return [f"entry {key}: not a table"]
    table = cast(dict[str, Any], entry)
    status = table.get("status")
    if status not in STATUSES:
        return [f"entry {key}: status must be one of {', '.join(STATUSES)}, got {status!r}"]
    errors = [f"entry {key}: unknown key {extra!r}" for extra in sorted(set(table) - ENTRY_KEYS[status])]
    gap = table.get("gap")
    if gap is not None and (not isinstance(gap, str) or not gap.strip()):
        errors.append(f"entry {key}: gap names the part still prose, as one line")
    if status == "judgment":
        reason = table.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"entry {key}: judgment needs a one-line reason")
    else:
        by = table.get("by")
        specs = cast(list[Any], by) if isinstance(by, list) else []
        if not specs or not all(isinstance(s, str) and parse_enforcer(s) for s in specs):
            errors.append(f'entry {key}: {status} needs by = ["<repo>:<path>[#needle]", ...]')
    return errors


def check(root: Path, workspace: Path) -> Report:
    registry_path = root / REGISTRY
    if not registry_path.exists():
        return Report([f"no registry at {REGISTRY}"], [], "coverage: unknown (no registry)")
    try:
        registry = tomllib.loads(registry_path.read_text())
    except tomllib.TOMLDecodeError as error:
        return Report([f"{REGISTRY} does not parse: {error}"], [], "coverage: unknown (registry does not parse)")

    fails = [f"{REGISTRY}: unknown key {key!r}" for key in sorted(set(registry) - TOP_KEYS)]
    notes: list[str] = []
    deferred = {str(d) for d in cast(list[Any], registry.get("deferred", []))}
    entries = cast(dict[str, Any], registry.get("bullet", {}))
    bullets = all_bullets(root)
    by_id = {b.id: b for b in bullets}
    known_directives = {b.directive for b in bullets} | {
        p.name.split("-", 1)[0] for p in (root / DIRECTIVES).glob("[0-9]*.md")
    }
    fails += [f"deferred directive {d} has no file" for d in sorted(deferred - known_directives)]

    unregistered: dict[str, list[Bullet]] = defaultdict(list)
    orphans: dict[str, list[str]] = defaultdict(list)
    counts: dict[str, int] = dict.fromkeys(STATUSES, 0)
    unclassified = 0
    unchecked = 0
    partial = 0
    for bullet in by_id.values():
        if bullet.id in entries:
            continue
        if bullet.directive in deferred:
            unclassified += 1
        else:
            unregistered[bullet.directive].append(bullet)
    siblings = Siblings(workspace)
    wanted: dict[str, set[str]] = defaultdict(set)
    for entry in entries.values():
        if isinstance(entry, dict) and cast(dict[str, Any], entry).get("status") == "enforced":
            for spec in cast(list[Any], cast(dict[str, Any], entry).get("by", [])):
                enforcer = parse_enforcer(spec) if isinstance(spec, str) else None
                if enforcer is not None and enforcer.repo != THIS_REPO:
                    wanted[enforcer.repo].add(enforcer.path)
    for repo, paths in wanted.items():
        siblings.load(repo, paths)
    for key, entry in entries.items():
        errors = _entry_errors(key, entry)
        fails += errors
        if key not in by_id:
            orphans[key.split("-", 1)[0]].append(key)
            continue
        if errors:
            continue
        table = cast(dict[str, Any], entry)
        status = cast(str, table["status"])
        counts[status] += 1
        partial += "gap" in table
        for spec in cast(list[str], table.get("by", [])):
            if status == "pending":
                notes.append(f"PENDING {key}: {spec}")
                continue
            enforcer = parse_enforcer(spec)
            assert enforcer is not None
            present, why = check_enforcer(root, siblings, enforcer)
            if present is False:
                fails.append(f"enforcer missing {key}: {spec}: {why}")
            elif present is None:
                unchecked += 1
                notes.append(f"UNCHECKED {key}: {spec}: {why}")

    for directive in sorted(unregistered):
        for bullet in unregistered[directive]:
            rel = bullet.path.relative_to(root)
            fails.append(f"unregistered {bullet.id} ({rel}:{bullet.line}): {bullet.text[:100]}")
    for directive in sorted(orphans):
        for key in orphans[directive]:
            fails.append(f"orphan entry {key}: no such bullet in directive {directive}")
        if len(orphans[directive]) == 1 and len(unregistered[directive]) == 1:
            fails.append(f"reworded? rename entry {orphans[directive][0]} -> {unregistered[directive][0].id}")
    if deferred:
        notes.append(f"DEFERRED directives {', '.join(sorted(deferred))}: {unclassified} bullets not classified yet")

    total = len(by_id)
    coverage = (
        f"coverage: {counts['enforced']} enforced ({partial} with a named gap) / {counts['pending']} pending / {counts['judgment']} judgment"
        f" / {unclassified + sum(len(v) for v in unregistered.values())} unclassified of {total} bullets;"
        f" {unchecked} enforcer pointers unchecked"
    )
    return Report(fails, notes, coverage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="enforcement", description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--workspace", type=Path, default=Path(os.environ.get("ENFORCEMENT_WORKSPACE", "~/workspace")).expanduser()
    )
    parser.add_argument("--ids", action="store_true", help="print every bullet's id, place and text, then exit")
    args = parser.parse_args(argv)
    root = cast(Path, args.root).resolve()
    if args.ids:
        for bullet in all_bullets(root):
            print(f"{bullet.id}\t{bullet.path.relative_to(root)}:{bullet.line}\t{bullet.text}")
        return 0
    report = check(root, cast(Path, args.workspace))
    for line in [*report.notes, *(f"FAIL {f}" for f in report.fails), report.coverage]:
        print(line)
    print("ENFORCEMENT: PASS" if report.ok else f"ENFORCEMENT: FAIL ({len(report.fails)})")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
