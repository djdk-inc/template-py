"""frgroup: a branch builds one FR group (directive 44).

    frgroup [--head REV] [--branch NAME] [--main REF] [--root DIR]
    frgroup --stdin          (in a pre-push hook: the hook's stdin lines, one check per pushed branch)

The branch is every commit on the head that main lacks; main is --main, else origin/main, origin/master, a local main
or master, and none of them fails closed. The branch touches an FR when

  - a commit subject on it, merges included, names the FR: FR7, FR-007, FR #7, fr_7, Feature 7, FR13-17,
    FR13 to FR17, FR8/9, FR8, 9 and 10 (any Unicode dash reads as a hyphen);
  - a path it changes names the FR: tests/check_fr065.py, evals/fr7/case.toml;
  - a line it changes in PRODUCT.md lies in the FR's section (outside any FR section, a changed line that names it);
  - a commit message carries a line `FR-group: <group>`, which touches that group.

An FR's group is its `- **Group:** <name>` line as main's tip has it; an FR new on the branch takes the branch's
line; an FR with no line is a group of its own. A branch that changes an existing FR's group fails, unless it is docs
only and a commit says why in a `Regroup: <why>` trailer. More than one group fails, naming each group, its FRs and
what touched them, and the split to make: one branch per group, each from main.

A branch that names no FR: its changed paths count toward the open FRs whose `Touches:` globs hold them, if those
FRs are all in one group. Still none, it passes only when it is docs only, dependency files only, or a commit
carries `FR-group: none (<why>)`; changing code with no FR group named fails.

With --stdin, a push to main is passed (main moves only through land, which checks each branch it stacks) and an
exempt name is matched against the pushed branch. Without it, land's scratch tree is passed. A branch listed as
exempt on main's tip in pyproject.toml `[tool.frgroup] exempt = [...]` or package.json `"frgroup": {"exempt":
[...]}` passes (branches open before the rollout).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from frlint import FENCE, FR_HEADING, HEADING, parse, split_top

PRODUCT = "PRODUCT.md"
MAINS = ("refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master")
DOCS = {"PRODUCT.md", "HISTORY.md", "README.md", "AGENTS.md", "CLAUDE.md", "CHANGELOG.md", "LICENSE"}
DOC_DIRS = ("docs/",)
DEPS = {
    "uv.lock",
    "pyproject.toml",
    "package.json",
    "package-lock.json",
    "bun.lock",
    "bun.lockb",
    "lefthook.toml",
    "requirements.txt",
}
DEP_DIRS = (".github/",)
DASHES = str.maketrans({char: "-" for char in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"})
RANGE_CAP = 40
PREFIX = r"(?<![A-Za-z0-9])(?:fr|feature(?:\s+request)?)\s?[-_#.:]?\s?0*"
BARE_END = r"(?!\d)(?=\s*(?:$|[,/&:;.)\]]|and\b|or\b|fr))"
FIRST = re.compile(PREFIX + r"(\d+)(?![\d])", re.IGNORECASE)
SPAN = re.compile(
    r"\s*(?:--|-|\.\.|\bto\b|\bthrough\b|\bthru\b)\s*(?:" + PREFIX + r"(\d+)(?!\d)|0*(\d+)" + BARE_END + ")",
    re.IGNORECASE,
)
MORE = re.compile(
    r"\s*(?:(?:,|\band\b|\bor\b)\s*(?:" + PREFIX + r"(\d+)(?!\d)|0*(\d+)" + BARE_END + r")"
    r"|/\s*(?:" + PREFIX + r")?(\d+)(?!\d)|&\s*" + PREFIX + r"(\d+)(?!\d))",
    re.IGNORECASE,
)
PATH_ID = re.compile(r"(?<![A-Za-z0-9])fr[-_]?0*(\d+)(?![0-9])", re.IGNORECASE)
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
GROUP_TRAILER = "FR-group"
REGROUP_TRAILER = "Regroup"


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Section:
    key: str
    number: int
    start: int
    end: int
    group: str
    status: str
    touches: tuple[str, ...]


@dataclass
class Verdict:
    branch: str
    ok: bool
    lines: list[str] = field(default_factory=lambda: list[str]())


def ids(text: str) -> set[int]:
    text = text.translate(DASHES)
    found: set[int] = set()
    position = 0
    while match := FIRST.search(text, position):
        current = int(match.group(1))
        found.add(current)
        position = match.end()
        while True:
            span = SPAN.match(text, position)
            if span:
                end = int(span.group(1) or span.group(2))
                if current < end <= current + RANGE_CAP:
                    found.update(range(current, end + 1))
                else:
                    found.add(end)
                current, position = end, span.end()
                continue
            more = MORE.match(text, position)
            if more:
                current = int(next(group for group in more.groups() if group))
                found.add(current)
                position = more.end()
                continue
            break
    return found


def path_ids(path: str) -> set[int]:
    return {int(match.group(1)) for match in PATH_ID.finditer(path)}


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("`", "").replace("*", "")).strip().rstrip(".").lower()


def sections(text: str) -> list[Section]:
    fields = {fr.line: fr.fields for fr in parse(text).frs}
    lines = text.splitlines()
    found: list[Section] = []
    open_: list[tuple[str, int, int, int]] = []
    fenced = False

    def close(at: int, level: int) -> None:
        while open_ and open_[-1][3] >= level:
            key, number, start, _ = open_.pop()
            data = fields.get(start, {})
            group = norm(data.get("group", "")) or key.lower()
            touches = tuple(part.strip("`") for part in split_top(data.get("touches", "")) if part.strip("` "))
            found.append(Section(key, number, start, at, group, norm(data.get("status", "")), touches))

    for number, raw in enumerate(lines, start=1):
        if FENCE.match(raw):
            fenced = not fenced
            continue
        heading = None if fenced else HEADING.match(raw)
        if not heading:
            continue
        level = len(heading.group(1))
        close(number - 1, level)
        if fr := FR_HEADING.match(heading.group(2)):
            digits = fr.group(1)
            key = f"FR{int(digits)}" if digits.isdigit() else f"FR-NNN@{number}"
            open_.append((key, int(digits) if digits.isdigit() else 0, number, level))
    close(len(lines), 0)
    return sorted(found, key=lambda section: section.start)


def git(root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise Refused(f"git {' '.join(args)}: {result.stderr.strip() or result.returncode}")
    return result.stdout if result.returncode == 0 else ""


def resolve(root: Path, ref: str) -> str | None:
    found = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip()
    return found or None


def main_ref(root: Path, explicit: str | None) -> str:
    if explicit:
        if resolve(root, explicit) is None:
            raise Refused(f"main {explicit} does not resolve")
        return explicit
    for ref in MAINS:
        if resolve(root, ref):
            return ref
    raise Refused("no main to compare against (origin/main, origin/master, main, master): fails closed")


def show(root: Path, rev: str, path: str) -> str:
    return git(root, "show", f"{rev}:{path}", check=False)


def config(root: Path, rev: str) -> dict[str, object] | None:
    table: object = None
    pyproject = show(root, rev, "pyproject.toml")
    if pyproject:
        try:
            tool = tomllib.loads(pyproject).get("tool", {})
        except tomllib.TOMLDecodeError as error:
            raise Refused(f"main's pyproject.toml does not parse: {error}") from error
        if isinstance(tool, dict) and "frgroup" in tool:
            table = cast(dict[str, object], tool)["frgroup"]
    package = show(root, rev, "package.json")
    if table is None and package:
        try:
            manifest: object = json.loads(package)
        except json.JSONDecodeError as error:
            raise Refused(f"main's package.json does not parse: {error}") from error
        if isinstance(manifest, dict) and "frgroup" in manifest:
            table = cast(dict[str, object], manifest)["frgroup"]
    if table is None:
        return None
    if not isinstance(table, dict):
        raise Refused("main's frgroup config is not a table")
    settings = cast(dict[str, object], table)
    exempt = settings.get("exempt", [])
    if not isinstance(exempt, list) or not all(isinstance(entry, str) for entry in cast(list[object], exempt)):
        raise Refused("main's frgroup exempt is not a list of branch names")
    return settings


def in_land_tree(root: Path) -> bool:
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False).strip()
    top = git(root, "rev-parse", "--show-toplevel", check=False).strip()
    return bool(common and top) and Path(top).resolve() == (Path(common) / "land" / "tree").resolve()


def is_doc(path: str) -> bool:
    return path in DOCS or path.startswith(DOC_DIRS)


def changed_lines(diff: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    old: list[tuple[int, str]] = []
    new: list[tuple[int, str]] = []
    old_at = new_at = 0
    for raw in diff.splitlines():
        if hunk := HUNK.match(raw):
            old_at, new_at = int(hunk.group(1)), int(hunk.group(3))
            continue
        if raw.startswith(("+++", "---")):
            continue
        if raw.startswith("-"):
            old.append((old_at, raw[1:]))
            old_at += 1
        elif raw.startswith("+"):
            new.append((new_at, raw[1:]))
            new_at += 1
        elif raw.startswith(" "):
            old_at += 1
            new_at += 1
    return old, new


def owner(found: list[Section], line: int) -> Section | None:
    inside = [section for section in found if section.start <= line <= section.end]
    return max(inside, key=lambda section: section.start) if inside else None


def trailers(root: Path, base: str, head: str, key: str) -> list[tuple[str, str]]:
    line = re.compile(rf"^\s*{re.escape(key)}\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
    found: list[tuple[str, str]] = []
    for record in git(root, "log", "--format=%h%n%B%x1e", f"{base}..{head}").split("\x1e"):
        sha, _, body = record.strip().partition("\n")
        found.extend((sha, value) for value in line.findall(body))
    return found


def balanced(text: str) -> bool:
    return sum(1 for line in text.splitlines() if FENCE.match(line)) % 2 == 0


def check(
    root: Path,
    head: str = "HEAD",
    branch: str | None = None,
    main: str | None = None,
    require_config: bool = False,
    in_hook: bool = False,
) -> Verdict:
    head_sha = resolve(root, head)
    if head_sha is None:
        raise Refused(f"head {head} does not resolve")
    name = branch or git(root, "branch", "--show-current", check=False).strip() or head_sha[:10]
    if not in_hook and not require_config and in_land_tree(root):
        return Verdict(name, True, ["skipped: land's scratch tree (land checks each branch it stacks)"])
    tip = main_ref(root, main)
    base = git(root, "merge-base", tip, head_sha, check=False).strip()
    if not base and git(root, "rev-parse", "--is-shallow-repository", check=False).strip() == "true":
        raise Refused("a shallow clone hides the merge base: run git fetch --unshallow origin, then push again")
    if not base:
        raise Refused(f"{name} shares no history with main: fails closed")
    settings = config(root, tip)
    if settings is None and require_config:
        return Verdict(name, True, ["skipped: main has no [tool.frgroup] table"])
    if name in cast(list[str], (settings or {}).get("exempt", [])):
        return Verdict(name, True, [f"skipped: {name} is exempt (open before the rollout)"])
    if base == head_sha:
        return Verdict(name, True, [f"{name}: nothing on it that main lacks"])
    paths = [line for line in git(root, "diff", "--no-renames", "--name-only", base, head_sha).splitlines() if line]
    head_text = show(root, head_sha, PRODUCT)
    if PRODUCT in paths and not balanced(head_text):
        return Verdict(name, False, [f"{name}: {PRODUCT} has an unclosed code fence, so its FR sections can't be read"])

    tip_sections = sections(show(root, tip, PRODUCT))
    base_sections = sections(show(root, base, PRODUCT))
    head_sections = sections(head_text)
    known: dict[str, Section] = {section.key: section for section in head_sections}
    known.update({section.key: section for section in tip_sections if not section.key.startswith("FR-NNN")})
    head_by_key = {section.key: section for section in head_sections}
    regrouped = [
        f"{section.key} moves from group {section.group} to {head_by_key[section.key].group}"
        for section in base_sections
        if not section.key.startswith("FR-NNN")
        and section.key in head_by_key
        and head_by_key[section.key].group != section.group
    ]
    if paths and all(is_doc(path) for path in paths):
        if regrouped and not trailers(root, base, head_sha, REGROUP_TRAILER):
            return Verdict(name, False, [*regrouped, f"regrouping says why: add a trailer '{REGROUP_TRAILER}: <why>'"])
        return Verdict(name, True, [f"{name}: docs only (writing FRs is not building them)", *regrouped])
    fails = [f"{line}: regroup on main, in a docs-only branch, at workshop time" for line in regrouped]

    touched: dict[str, list[str]] = {}
    notes: list[str] = []

    def touch(key: str, why: str) -> None:
        if key not in known:
            notes.append(f"note: {key} ({why}) is not an FR in {PRODUCT}; ignored")
            return
        reasons = touched.setdefault(key, [])
        if why not in reasons:
            reasons.append(why)

    for line in git(root, "log", "--format=%h %s", f"{base}..{head_sha}").splitlines():
        sha, _, subject = line.partition(" ")
        for number in sorted(ids(subject)):
            touch(f"FR{number}", f"commit {sha}")
    for path in paths:
        for number in sorted(path_ids(path)):
            touch(f"FR{number}", f"path {path}")
    if PRODUCT in paths:
        old, new = changed_lines(git(root, "diff", "--no-renames", "-U0", base, head_sha, "--", PRODUCT))
        for found, lines in ((base_sections, old), (head_sections, new)):
            for number, text in lines:
                if not text.strip():
                    continue
                section = owner(found, number)
                if section is not None:
                    touch(section.key, PRODUCT)
                else:
                    for fr in sorted(ids(text)):
                        touch(f"FR{fr}", PRODUCT)

    groups = {section.group for section in known.values()}
    declared: dict[str, list[str]] = {}
    none_why: list[str] = []
    for sha, value in trailers(root, base, head_sha, GROUP_TRAILER):
        if value.lower().startswith("none"):
            none_why.append(f"commit {sha}: {value}")
        elif norm(value) in groups:
            declared.setdefault(norm(value), []).append(f"{GROUP_TRAILER} trailer, commit {sha}")
        else:
            fails.append(f"commit {sha}: {GROUP_TRAILER}: {value} names no group in {PRODUCT}")

    if not touched and not declared:
        open_sections = [s for s in known.values() if s.touches and not s.status.startswith(("done", "dropped"))]
        for path in paths:
            hits = [s for s in open_sections if any(fnmatch.fnmatch(path, glob) for glob in s.touches)]
            if len({s.group for s in hits}) == 1:
                for section in hits:
                    touch(section.key, f"Touches {path}")
            elif hits:
                notes.append(f"note: {path} is in the Touches of {len({s.group for s in hits})} groups")

    by_group: dict[str, list[str]] = {}
    for key in touched:
        by_group.setdefault(known[key].group, []).append(key)
    for group in declared:
        by_group.setdefault(group, [])
    order = sorted(by_group, key=lambda group: (group not in declared or not by_group[group], group))

    def describe(group: str) -> str:
        parts = [f"{key} ({'; '.join(touched[key])})" for key in sorted(by_group[group], key=lambda k: known[k].start)]
        return f"  group {group}: " + ", ".join(parts + declared.get(group, []))

    listing = [describe(group) for group in order]
    if len(by_group) > 1:
        fails.append(f"{name} builds {len(by_group)} FR groups; a branch builds one (directive 44):")
        fails.extend(listing)
        fails.append(
            "split: one branch per group, each from main; report one line per group, "
            "'SPLIT <group>: <FRs> -> <branch>', so the coordinator starts a session per group"
        )
    if not by_group and not fails:
        if none_why:
            return Verdict(name, True, [f"{name}: outside every FR group ({'; '.join(none_why)})", *notes])
        if all(is_doc(path) or path in DEPS or path.startswith(DEP_DIRS) for path in paths):
            return Verdict(name, True, [f"{name}: dependency and tooling files only", *notes])
        fails.append(
            f"{name} changes code but names no FR group: name its FRs in a commit subject, or add a trailer "
            f"'{GROUP_TRAILER}: <group>' (or '{GROUP_TRAILER}: none (<why>)' for work outside every FR)"
        )
    if fails:
        return Verdict(name, False, [*fails, *notes])
    return Verdict(name, True, [f"{name}: one FR group", *listing, *notes])


def pushed(lines: Sequence[str]) -> tuple[list[tuple[str, str]], list[str]]:
    targets: list[tuple[str, str]] = []
    notes: list[str] = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        _, local_sha, remote_ref, _ = parts
        if set(local_sha) == {"0"} or not remote_ref.startswith("refs/heads/"):
            continue
        name = remote_ref.removeprefix("refs/heads/")
        if name in {"main", "master"}:
            notes.append(f"skipped: {name} moves only through land, which checks each branch it stacks")
            continue
        targets.append((local_sha, name))
    return targets, notes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frgroup", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--head", default="HEAD", help="the branch tip to check (default HEAD)")
    parser.add_argument("--branch", help="the branch's name (default: the current branch)")
    parser.add_argument("--main", help="the main ref (default: origin/main, origin/master, main, master)")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the repository (default: the working directory)")
    parser.add_argument("--stdin", action="store_true", help="read pre-push lines and check each pushed branch")
    args = parser.parse_args(argv)
    if args.stdin:
        targets, lines = pushed(sys.stdin.read().splitlines())
        jobs = [(sha, name, True) for sha, name in targets]
    else:
        jobs, lines = [(args.head, args.branch, False)], []
    red = False
    for head, name, in_hook in jobs:
        try:
            verdict = check(args.root, head, name, args.main, in_hook=in_hook)
        except Refused as error:
            lines.append(f"RED: {error}")
            red = True
            continue
        lines.extend(verdict.lines if verdict.ok else [*verdict.lines, "scope is soft: this is a note, not a refusal"])
    for line in lines:
        sys.stdout.write(f"{line}\n" if line.startswith("  ") else f"frgroup: {line}\n")
    return 1 if red else 0
