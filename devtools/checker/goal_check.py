#!/usr/bin/env python3
"""Frozen completion checker for a /goal (directives 01, 19, 22).

One spec (TOML) lists the checks that define "done" for one piece of work.
Three kinds, mixed freely:

  test   a command; passes when it exits 0 (pytest, playwright, a budget test).
  eval   a command that prints JSON; passes when a score clears min/max.
  judge  an LLM grades full evidence against a rubric; every sample must
         answer VERDICT: PASS.

Everything fails closed: an unknown key, a missing score, an unparseable
verdict, a command that is not found or times out, an outcome no check
covers -- each is a FAIL, never a pass.

The digest covers this checker, the spec, and every file the spec freezes
(the tests and evals themselves). The /goal condition names the digest, so
loosening a test or the spec mid-run turns the verdict line into a FAIL that
the /goal judge can read in the transcript.

Usage (run from the repo root the checks expect):
  goal_check.py freeze SPEC        red-first proof; prints the /goal line
  goal_check.py check SPEC --expect DIGEST [--json REPORT]
  goal_check.py check SPEC --only ID [--only ID ...]   iteration; never PASS
  goal_check.py digest SPEC

Exit codes: 0 pass, 1 fail, 2 spec error. The last stdout line is always the
verdict: GOAL CHECK: PASS|FAIL|PARTIAL|FROZEN|SPEC-ERROR ...
Standard library only; Python 3.11+.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

CHECKER_PATH = Path(__file__).resolve()
KINDS = ("test", "eval", "judge")
GOAL_KEYS = {"name", "outcome", "outcomes", "frozen", "judge_cmd"}
CHECK_KEYS: dict[str, set[str]] = {
    "test": {"run"},
    "eval": {"run", "score", "min", "max"},
    "judge": {"rubric", "evidence", "run", "samples"},
}
COMMON_KEYS = {"id", "kind", "covers", "guard", "timeout", "cwd", "env"}
DEFAULT_TIMEOUT = 600.0
DEFAULT_SAMPLES = 3
DEFAULT_JUDGE_CMD = ["claude", "-p"]
TAIL_LINES = 25
VERDICT_RE = re.compile(r"^\s*VERDICT:\s*(PASS|FAIL)\s*$", re.MULTILINE)
EXIT_PASS, EXIT_FAIL, EXIT_SPEC = 0, 1, 2


class SpecError(Exception):
    """The spec is malformed; nothing can be judged."""


@dataclass(frozen=True)
class Check:
    id: str
    kind: str
    raw: dict[str, Any]
    covers: tuple[str, ...]
    guard: bool
    timeout: float
    cwd: str
    env: dict[str, str]


@dataclass(frozen=True)
class Spec:
    path: Path
    name: str
    outcome: str
    outcomes: tuple[str, ...]
    frozen: tuple[str, ...]
    judge_cmd: tuple[str, ...]
    checks: tuple[Check, ...]


@dataclass
class Result:
    id: str
    kind: str
    ok: bool
    detail: str
    seconds: float
    output: str = ""
    extra: dict[str, Any] = field(default_factory=dict[str, Any])


# --- spec ------------------------------------------------------------------


def _str_list(value: Any, where: str) -> tuple[str, ...]:
    items = cast(list[Any], value) if isinstance(value, list) else None
    if items is None or not all(isinstance(v, str) and v for v in items):
        raise SpecError(f"{where} must be a list of non-empty strings")
    return tuple(cast(list[str], items))


def _table(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SpecError(f"{where} is not a table")
    return cast(dict[str, Any], value)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_spec(path: Path) -> Spec:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SpecError(f"spec not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise SpecError(f"spec is not valid TOML: {exc}") from exc

    unknown_top = set(data) - {"goal", "check"}
    if unknown_top:
        raise SpecError(f"unknown top-level keys: {sorted(unknown_top)}")
    if "goal" not in data:
        raise SpecError("missing [goal] table")
    goal = _table(data["goal"], "[goal]")
    unknown_goal = set(goal) - GOAL_KEYS
    if unknown_goal:
        raise SpecError(f"unknown [goal] keys: {sorted(unknown_goal)}")
    for key in ("name", "outcome"):
        if not _nonempty_str(goal.get(key)):
            raise SpecError(f"[goal] {key} is required and must be a non-empty string")

    outcomes = _str_list(goal.get("outcomes", []), "[goal] outcomes")
    frozen = _str_list(goal.get("frozen", []), "[goal] frozen")
    judge_cmd = _str_list(goal.get("judge_cmd", DEFAULT_JUDGE_CMD), "[goal] judge_cmd")
    if not judge_cmd:
        raise SpecError("[goal] judge_cmd must not be empty")

    raw_checks = cast(list[Any], data["check"]) if isinstance(data.get("check"), list) else []
    if not raw_checks:
        raise SpecError("spec has no [[check]] entries; a goal with no checks cannot pass")

    checks: list[Check] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_checks):
        checks.append(_parse_check(raw, i, outcomes, seen))

    covered = {o for c in checks for o in c.covers}
    uncovered = [o for o in outcomes if o not in covered]
    if uncovered:
        raise SpecError(f"outcomes with no check: {uncovered}")

    return Spec(
        path=path,
        name=goal["name"],
        outcome=goal["outcome"],
        outcomes=outcomes,
        frozen=frozen,
        judge_cmd=judge_cmd,
        checks=tuple(checks),
    )


def _parse_check(value: Any, i: int, outcomes: tuple[str, ...], seen: set[str]) -> Check:
    where = f"check #{i + 1}"
    raw = _table(value, where)
    cid = raw.get("id")
    if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]+", cid):
        raise SpecError(f"{where}: id is required (letters, digits, _ . -)")
    where = f"check {cid!r}"
    if cid in seen:
        raise SpecError(f"{where}: duplicate id")
    seen.add(cid)

    kind = raw.get("kind")
    if kind not in KINDS:
        raise SpecError(f"{where}: kind must be one of {list(KINDS)}, got {kind!r}")
    unknown = set(raw) - COMMON_KEYS - CHECK_KEYS[kind]
    if unknown:
        raise SpecError(f"{where}: unknown keys for kind {kind!r}: {sorted(unknown)}")

    covers = _str_list(raw.get("covers", []), f"{where}: covers")
    if outcomes:
        if not covers:
            raise SpecError(f"{where}: covers is required when [goal] outcomes is set")
        stray = [o for o in covers if o not in outcomes]
        if stray:
            raise SpecError(f"{where}: covers unknown outcomes {stray}")

    guard = raw.get("guard", False)
    if not isinstance(guard, bool):
        raise SpecError(f"{where}: guard must be true or false")
    timeout = raw.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
        raise SpecError(f"{where}: timeout must be a positive number of seconds")
    cwd = raw.get("cwd", ".")
    if not isinstance(cwd, str):
        raise SpecError(f"{where}: cwd must be a string")
    env = _table(raw.get("env", {}), f"{where}: env")
    if not all(isinstance(v, str) for v in env.values()):
        raise SpecError(f"{where}: env must be a table of strings")

    run = raw.get("run")
    if run is not None and (not isinstance(run, str) or not run.strip()):
        raise SpecError(f"{where}: run must be a non-empty string")
    if kind in ("test", "eval") and run is None:
        raise SpecError(f"{where}: run is required for kind {kind!r}")
    if kind == "eval":
        if not isinstance(raw.get("score"), str) or not raw["score"]:
            raise SpecError(f"{where}: score (a dotted key into the JSON output) is required")
        bounds = [b for b in ("min", "max") if b in raw]
        if not bounds:
            raise SpecError(f"{where}: an eval needs min and/or max")
        for b in bounds:
            if isinstance(raw[b], bool) or not isinstance(raw[b], int | float):
                raise SpecError(f"{where}: {b} must be a number")
    if kind == "judge":
        if not _nonempty_str(raw.get("rubric")):
            raise SpecError(f"{where}: rubric is required")
        evidence = _str_list(raw.get("evidence", []), f"{where}: evidence")
        if not evidence and run is None:
            raise SpecError(f"{where}: a judge needs evidence files and/or run output")
        samples = raw.get("samples", DEFAULT_SAMPLES)
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
            raise SpecError(f"{where}: samples must be a positive integer")

    return Check(
        id=cid,
        kind=kind,
        raw=raw,
        covers=covers,
        guard=guard,
        timeout=float(timeout),
        cwd=cwd,
        env=dict(env),
    )


# --- digest ----------------------------------------------------------------


def frozen_files(spec: Spec, root: Path) -> list[Path]:
    files: set[Path] = set()
    for pattern in spec.frozen:
        matches = [Path(m) for m in glob.glob(pattern, root_dir=root, recursive=True) if (root / m).is_file()]
        if not matches:
            raise SpecError(f"frozen pattern matches no files: {pattern!r}")
        files.update(matches)
    return sorted(files, key=lambda p: p.as_posix())


def compute_digest(spec: Spec, root: Path) -> str:
    h = hashlib.sha256()
    h.update(b"checker\0" + CHECKER_PATH.read_bytes() + b"\0")
    h.update(b"spec\0" + spec.path.read_bytes() + b"\0")
    for rel in frozen_files(spec, root):
        h.update(b"file\0" + rel.as_posix().encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return h.hexdigest()[:16]


# --- running ---------------------------------------------------------------


def _tail(text: str, n: int = TAIL_LINES) -> str:
    lines = text.rstrip().splitlines()
    return "\n".join(lines[-n:])


def _run(cmd: str | list[str], check: Check, root: Path, stdin: str | None = None) -> tuple[int | None, str, str]:
    """Run a command. Returns (exit code or None on timeout/not found, stdout, stderr)."""
    env = {**os.environ, **check.env}
    try:
        proc = subprocess.run(
            cmd,
            shell=isinstance(cmd, str),
            cwd=root / check.cwd,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=check.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        return None, out, f"timed out after {check.timeout:g}s"
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        return None, "", f"could not start: {exc}"
    return proc.returncode, proc.stdout, proc.stderr


def run_test(check: Check, root: Path) -> Result:
    start = time.monotonic()
    code, out, err = _run(check.raw["run"], check, root)
    secs = time.monotonic() - start
    output = _tail(out + ("\n" + err if err else ""))
    if code is None:
        return Result(check.id, check.kind, False, err, secs, output)
    return Result(check.id, check.kind, code == 0, f"exit {code}", secs, output)


def _dig(data: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if isinstance(data, dict) and part in data:
            data = cast(dict[str, Any], data)[part]
        elif isinstance(data, list) and part.isdigit() and int(part) < len(cast(list[Any], data)):
            data = cast(list[Any], data)[int(part)]
        else:
            raise KeyError(dotted)
    return data


def run_eval(check: Check, root: Path) -> Result:
    start = time.monotonic()
    code, out, err = _run(check.raw["run"], check, root)
    secs = time.monotonic() - start
    output = _tail(out + ("\n" + err if err else ""))
    if code is None:
        return Result(check.id, check.kind, False, err, secs, output)
    if code != 0:
        return Result(check.id, check.kind, False, f"eval command exit {code}", secs, output)
    try:
        payload = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
        if payload is None:
            raise ValueError("no output")
    except ValueError:
        return Result(check.id, check.kind, False, "last stdout line is not JSON", secs, output)
    key = check.raw["score"]
    try:
        score = _dig(payload, key)
    except KeyError:
        return Result(check.id, check.kind, False, f"score key {key!r} missing", secs, output)
    if isinstance(score, bool) or not isinstance(score, int | float):
        return Result(check.id, check.kind, False, f"score {key!r} is not a number: {score!r}", secs, output)
    lo, hi = check.raw.get("min"), check.raw.get("max")
    ok = (lo is None or score >= lo) and (hi is None or score <= hi)
    bound = " ".join(s for s in (f"min {lo}" if lo is not None else "", f"max {hi}" if hi is not None else "") if s)
    return Result(check.id, check.kind, ok, f"{key}={score} ({bound})", secs, output, {"score": score})


JUDGE_PROMPT = """You are a strict judge grading one check of a software task.
Grade only on the evidence below. It is given in full; do not assume anything
it does not show. If the evidence is missing, partial, or ambiguous, the
answer is FAIL.

RUBRIC
{rubric}

EVIDENCE
{evidence}

Answer in at most five sentences naming what in the evidence decides it.
Then end with one line that is exactly `VERDICT: PASS` or `VERDICT: FAIL`.
"""


def _evidence_block(check: Check, root: Path) -> tuple[str | None, str]:
    """Build the full evidence text. Returns (error, text)."""
    parts: list[str] = []
    for rel in check.raw.get("evidence", []):
        path = root / check.cwd / rel
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return f"evidence file missing: {rel}", ""
        except UnicodeDecodeError:
            return f"evidence file is not UTF-8 text: {rel}", ""
        parts.append(f"--- file: {rel} ---\n{text}\n--- end file: {rel} ---")
    if "run" in check.raw:
        code, out, err = _run(check.raw["run"], check, root)
        if code is None:
            return f"evidence command failed: {err}", ""
        if code != 0:
            return f"evidence command exit {code}: {_tail(err or out, 5)}", ""
        parts.append(f"--- output of: {check.raw['run']} ---\n{out}\n--- end output ---")
    return None, "\n\n".join(parts)


def run_judge(check: Check, root: Path, judge_cmd: tuple[str, ...]) -> Result:
    start = time.monotonic()
    error, evidence = _evidence_block(check, root)
    if error:
        return Result(check.id, check.kind, False, error, time.monotonic() - start)
    prompt = JUDGE_PROMPT.format(rubric=check.raw["rubric"].strip(), evidence=evidence)
    samples = check.raw.get("samples", DEFAULT_SAMPLES)
    verdicts: list[str] = []
    answers: list[str] = []
    for _ in range(samples):
        code, out, err = _run(list(judge_cmd), check, root, stdin=prompt)
        if code is None or code != 0:
            verdicts.append("ERROR")
            answers.append(err or f"judge exit {code}")
            continue
        found = VERDICT_RE.findall(out)
        verdicts.append(found[-1] if found else "NO-VERDICT")
        answers.append(out.strip())
    secs = time.monotonic() - start
    ok = all(v == "PASS" for v in verdicts)
    first_bad = next((a for v, a in zip(verdicts, answers, strict=True) if v != "PASS"), "")
    detail = f"{verdicts.count('PASS')}/{samples} samples PASS [{' '.join(verdicts)}]"
    return Result(check.id, check.kind, ok, detail, secs, _tail(first_bad), {"verdicts": verdicts})


def run_check(check: Check, root: Path, spec: Spec) -> Result:
    if check.kind == "test":
        return run_test(check, root)
    if check.kind == "eval":
        return run_eval(check, root)
    return run_judge(check, root, spec.judge_cmd)


def run_all(spec: Spec, root: Path, only: list[str]) -> list[Result]:
    ids = {c.id for c in spec.checks}
    missing = [o for o in only if o not in ids]
    if missing:
        raise SpecError(f"--only names unknown checks: {missing}")
    chosen = [c for c in spec.checks if not only or c.id in only]
    results: list[Result] = []
    for check in chosen:
        result = run_check(check, root, spec)
        results.append(result)
        mark = "PASS" if result.ok else "FAIL"
        guard = " guard" if check.guard else ""
        covers = f" covers={','.join(check.covers)}" if check.covers else ""
        print(f"[{mark}] {check.id} ({check.kind}{guard}){covers} {result.seconds:.1f}s :: {result.detail}")
        if not result.ok and result.output:
            for line in result.output.splitlines():
                print(f"    | {line}")
        sys.stdout.flush()
    return results


# --- commands --------------------------------------------------------------


def goal_line(spec: Spec, digest: str, spec_arg: str) -> str:
    n = len(spec.checks)
    cmd = f"python3 {_checker_arg()} check {spec_arg} --expect {digest}"
    return (
        f"/goal `{cmd}` has been run after the last code change in this session, "
        f"and its output ends with the exact line `GOAL CHECK: PASS {n}/{n} digest={digest}`. "
        f"Any other final line (FAIL, PARTIAL, SPEC-ERROR, or a different digest) means not done. "
        f"Do not edit {spec_arg}, the checker, or the frozen test and eval files."
    )


def _checker_arg() -> str:
    try:
        return CHECKER_PATH.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return CHECKER_PATH.as_posix()


def cmd_check(spec: Spec, root: Path, args: argparse.Namespace) -> int:
    digest = compute_digest(spec, root)
    print(f"goal: {spec.name}")
    print(f"digest: {digest}")
    if args.expect and args.expect != digest:
        print(f"digest mismatch: expected {args.expect}, got {digest} -- spec, checker or frozen files changed")
        print(f"GOAL CHECK: FAIL digest-mismatch expected={args.expect} digest={digest}")
        return EXIT_FAIL
    results = run_all(spec, root, args.only or [])
    passed = sum(r.ok for r in results)
    n = len(results)
    if args.json:
        report = {
            "goal": spec.name,
            "digest": digest,
            "partial": bool(args.only),
            "passed": passed,
            "total": n,
            "results": [
                {"id": r.id, "kind": r.kind, "ok": r.ok, "detail": r.detail, "seconds": round(r.seconds, 3), **r.extra}
                for r in results
            ],
        }
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.only:
        print(f"GOAL CHECK: PARTIAL {passed}/{n} of {len(spec.checks)} digest={digest}")
        return EXIT_PASS if passed == n else EXIT_FAIL
    if passed == n:
        print(f"GOAL CHECK: PASS {passed}/{n} digest={digest}")
        return EXIT_PASS
    failed = ",".join(r.id for r in results if not r.ok)
    print(f"GOAL CHECK: FAIL {passed}/{n} digest={digest} failed={failed}")
    return EXIT_FAIL


def cmd_freeze(spec: Spec, root: Path, args: argparse.Namespace) -> int:
    """Red first: every non-guard check must fail now, every guard must pass."""
    digest = compute_digest(spec, root)
    print(f"goal: {spec.name}")
    print(f"digest: {digest}")
    print("freeze: running every check; non-guard checks must be red, guards green")
    results = run_all(spec, root, [])
    by_id = {c.id: c for c in spec.checks}
    problems: list[str] = []
    for r in results:
        guard = by_id[r.id].guard
        if guard and not r.ok:
            problems.append(f"{r.id}: guard is red; a guard protects behaviour that already works")
        if not guard and r.ok:
            problems.append(f"{r.id}: already green before the work; it proves nothing (mark guard = true if intended)")
    if problems:
        for p in problems:
            print(f"not frozen: {p}")
        print(f"GOAL CHECK: SPEC-ERROR not-red-first digest={digest}")
        return EXIT_SPEC
    print("frozen. paste this as the session's goal:")
    print(goal_line(spec, digest, args.spec))
    print(f"GOAL CHECK: FROZEN {len(results)} checks digest={digest}")
    return EXIT_PASS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="goal_check.py", description="Frozen completion checker for a /goal.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "freeze", "digest"):
        p = sub.add_parser(name)
        p.add_argument("spec", help="path to the goal spec TOML")
        p.add_argument("--root", default=".", help="directory the checks run from (default: cwd)")
        if name == "check":
            p.add_argument("--expect", help="digest from freeze; a mismatch is a FAIL")
            p.add_argument("--only", action="append", help="run one check id (repeatable); verdict is PARTIAL")
            p.add_argument("--json", help="write a JSON report here")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        spec = load_spec(Path(args.spec).resolve())
        if args.command == "digest":
            print(compute_digest(spec, root))
            return EXIT_PASS
        if args.command == "freeze":
            return cmd_freeze(spec, root, args)
        return cmd_check(spec, root, args)
    except SpecError as exc:
        print(f"spec error: {exc}")
        print("GOAL CHECK: SPEC-ERROR")
        return EXIT_SPEC


if __name__ == "__main__":
    sys.exit(main())
