"""paved: each recurring job has one path — a Python entry point, a case set, a hook (directive 27).

A repo registers its paths in paved.toml, one [[path]] table per job:

    [[path]]
    job = "land"                         # the recurring job
    entry = "land"                       # the one entry command
    cases = "devtools:land/cases.toml"     # its case set: a path in this repo, or <repo>:<path>
    hook = ".githooks/pre-push"          # where the job happens; routes to the entry or denies, naming it

A case set is TOML: [[case]] records with `name`, `input` and `expect` ("pass", "fail" or "deny"), plus an optional
`reason` the outcome names. The job's own tests run its cases; paved checks the shape, not the run.

paved exits non-zero, one line per failure naming the job and the rule, when an entry lacks its entry point, case
set or hook; a case set has no failing or denial case; the hook file does not reference the entry command; or two
entries or two entry points serve one job.

A <repo>:<path> case set is a shared tool's: repo "devtools" (or the older name "development") resolves to this distribution's files (installed
with `uv tool install`, or this checkout), any other repo to the sibling checkout <workspace>/<repo>.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

CONFIG = "paved.toml"
FIELDS = ("job", "entry", "cases", "hook")
CASE_FIELDS = {"name", "input", "expect"}
OUTCOMES = {"pass", "fail", "deny"}
DENIALS = {"fail", "deny"}
SHARED = ("devtools", "development")
DISTRIBUTION = Path(__file__).resolve().parent.parent
SHARED_SPEC = re.compile(r"([A-Za-z0-9_.-]+):(.+)")


@dataclass(frozen=True)
class Failure:
    job: str
    rule: str

    def __str__(self) -> str:
        return f"{self.job}: {self.rule}"


def resolve(spec: str, root: Path, workspace: Path) -> Path:
    shared = SHARED_SPEC.fullmatch(spec)
    if shared is None:
        return root / spec
    repo, path = shared.groups()
    return (DISTRIBUTION if repo in SHARED else workspace / repo) / path


def references(text: str, command: str) -> bool:
    """True when a non-comment line names `command` as a whole word (a path segment like land/gate is not one)."""
    word = re.compile(rf"(?<![\w./-]){re.escape(command)}(?![\w/-])")
    return any(word.search(line) for line in text.splitlines() if not line.lstrip().startswith("#"))


def case_rule(path: Path, spec: str) -> str | None:
    try:
        raw = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        return f"case set {spec} is unreadable: {error}"
    cases = raw.get("case", [])
    if not isinstance(cases, list):
        return f"case set {spec}: `case` must be an array of [[case]] records"
    expects: list[str] = []
    for number, case in enumerate(cast(list[Any], cases), 1):
        if not isinstance(case, dict):
            return f"case set {spec}: case {number} is not a record"
        record = cast(dict[str, Any], case)
        missing = sorted(CASE_FIELDS - record.keys())
        if missing:
            return f"case set {spec}: case {number} lacks {', '.join(missing)}"
        if record["expect"] not in OUTCOMES:
            return f"case set {spec}: case {number} expects {record['expect']!r}, not one of {sorted(OUTCOMES)}"
        expects.append(record["expect"])
    if not DENIALS & set(expects):
        return f"case set {spec} has no failing or denial case"
    return None


def check_path(entry: dict[str, Any], root: Path, workspace: Path) -> list[Failure]:
    job = str(entry.get("job") or "?")
    fails: list[Failure] = []
    unknown = sorted(entry.keys() - set(FIELDS))
    if unknown:
        fails.append(Failure(job, f"unknown field {', '.join(unknown)} (fields: {', '.join(FIELDS)})"))
    if not entry.get("job"):
        fails.append(Failure(job, "lacks its job"))

    command = entry.get("entry")
    if isinstance(command, list):
        commands = [str(c) for c in cast(list[Any], command) if str(c).strip()]
        if len(commands) > 1:
            fails.append(Failure(job, f"two entry points serve one job: {', '.join(commands)}"))
        command = commands[0] if commands else None
    if not isinstance(command, str) or not command.strip():
        fails.append(Failure(job, "lacks its entry point"))
        command = None
    elif ("/" in command or command.endswith(".py")) and not (root / command.split()[0]).is_file():
        fails.append(Failure(job, f"lacks its entry point: {command.split()[0]} not found"))

    spec = entry.get("cases")
    if not isinstance(spec, str) or not spec.strip():
        fails.append(Failure(job, "lacks its case set"))
    elif not (cases := resolve(spec, root, workspace)).is_file():
        fails.append(Failure(job, f"lacks its case set: {spec} not found at {cases}"))
    elif (rule := case_rule(cases, spec)) is not None:
        fails.append(Failure(job, rule))

    hook = entry.get("hook")
    if not isinstance(hook, str) or not hook.strip():
        fails.append(Failure(job, "lacks its hook"))
    elif not (root / hook).is_file():
        fails.append(Failure(job, f"lacks its hook: {hook} not found"))
    elif command is not None and not references((root / hook).read_text(), command):
        fails.append(Failure(job, f"hook {hook} does not reference its entry command `{command}`"))
    return fails


def check(root: Path, workspace: Path) -> list[Failure]:
    config = root / CONFIG
    try:
        raw = tomllib.loads(config.read_text())
    except FileNotFoundError:
        return [Failure(CONFIG, f"no {CONFIG} at {root}: no job has a registered path")]
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        return [Failure(CONFIG, f"unreadable: {error}")]
    paths = raw.get("path", [])
    extra = sorted(raw.keys() - {"path"})
    fails = [Failure(CONFIG, f"unknown table {', '.join(extra)} (only [[path]])")] if extra else []
    if not isinstance(paths, list) or not paths:
        return [*fails, Failure(CONFIG, "registers no [[path]]")]
    entries = [cast(dict[str, Any], p) for p in cast(list[Any], paths) if isinstance(p, dict)]
    if len(entries) != len(cast(list[Any], paths)):
        fails.append(Failure(CONFIG, "every path must be a [[path]] table"))
    for entry in entries:
        fails.extend(check_path(entry, root, workspace))
    jobs = Counter(str(e.get("job")) for e in entries if e.get("job"))
    fails.extend(Failure(job, f"two entries serve one job ({n} entries)") for job, n in sorted(jobs.items()) if n > 1)
    return fails


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="paved", description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the repo to check (default: here)")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path(os.environ.get("PAVED_WORKSPACE", "~/workspace")).expanduser(),
        help="where sibling checkouts live, for <repo>:<path> case sets (default $PAVED_WORKSPACE or ~/workspace)",
    )
    args = parser.parse_args(argv)
    root = cast(Path, args.root).resolve()
    fails = check(root, cast(Path, args.workspace))
    for fail in fails:
        print(f"paved: {fail}", file=sys.stderr)
    if fails:
        print(f"paved: RED, {len(fails)} failure(s) in {root / CONFIG} (directive 27)", file=sys.stderr)
        return 1
    print(f"paved: every job in {root / CONFIG} has one entry, a case set with a denial case, and a hook")
    return 0
