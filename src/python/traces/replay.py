import importlib
import json
import random
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from traces.record import FORMAT, Diverged, Outcome, Recorder, execute, git, project_root, source_commit
from traces.redact import MAX_DEPTH, PLACEHOLDER, REPLAY_BASE, Json, Redactor, flatten, key_id, trace_key

PASS = "PASS"
FAIL = "FAIL"
RE_RECORD = "RE-RECORD"
CHANGED = "CHANGED"
NOT_REPLAYABLE = "NOT-REPLAYABLE"
STATUSES = (PASS, FAIL, RE_RECORD, CHANGED, NOT_REPLAYABLE)


@dataclass
class Result:
    name: str
    status: str
    command: str
    polarity: str
    frs: list[str]
    reason: str = ""
    side_effects: int = 0

    def line(self) -> str:
        frs = ",".join(self.frs) or "no FR"
        tail = f": {self.reason}" if self.reason else ""
        return f"{self.status} {self.name} {self.command} {self.polarity} [{frs}]{tail}"


@dataclass
class Summary:
    results: list[Result] = field(default_factory=lambda: [])
    corpus: int | None = None

    def counts(self) -> dict[str, int]:
        found = Counter(r.status for r in self.results)
        return {status: found.get(status, 0) for status in STATUSES}

    def by_fr(self) -> dict[str, dict[str, int]]:
        table: dict[str, Counter[str]] = {}
        for result in self.results:
            for fr in result.frs or ["no FR"]:
                table.setdefault(fr, Counter())[result.status] += 1
        return {fr: dict(table[fr]) for fr in sorted(table, key=fr_order)}

    def reasons(self, status: str) -> dict[str, int]:
        return dict(Counter(r.reason for r in self.results if r.status == status).most_common())

    def sampled(self) -> bool:
        return self.corpus is not None and self.corpus > len(self.results)

    def exit_code(self) -> int:
        return 1 if any(r.status == FAIL for r in self.results) else 0

    def lines(self) -> list[str]:
        counts = self.counts()
        total = len(self.results)
        sampled = f" (sampled {total} of {self.corpus}; --all replays every trace)" if self.sampled() else ""
        head = f"traces: {total}{sampled} | " + " ".join(f"{status}={counts[status]}" for status in STATUSES)
        frs = [f"{fr}: " + " ".join(f"{s}={n}" for s, n in sorted(c.items())) for fr, c in self.by_fr().items()]
        unreplayable = [f"  {n}x {reason}" for reason, n in self.reasons(NOT_REPLAYABLE).items()]
        return [
            *[r.line() for r in self.results],
            head,
            *frs,
            *(["not replayable, by reason:", *unreplayable] if unreplayable else []),
        ]

    def as_json(self) -> dict[str, Json]:
        return {
            "counts": cast(dict[str, Json], self.counts()),
            "by_fr": cast(dict[str, Json], self.by_fr()),
            "results": [cast(dict[str, Json], vars(r)) for r in self.results],
            "corpus": self.corpus if self.corpus is not None else len(self.results),
            "sampled": self.sampled(),
        }


def fr_order(fr: str) -> tuple[int, str]:
    number = fr.removeprefix("FR-")
    return (int(number), fr) if number.isdigit() else (10**9, fr)


def no_constant(name: str) -> Json:
    raise ValueError(f"{name} is not JSON")


def load(path: Path) -> dict[str, Json] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=no_constant)
    except (OSError, ValueError, RecursionError):
        return None
    return cast(dict[str, Json], data) if isinstance(data, dict) else None


def resolve(spec: str) -> Callable[..., object]:
    module, _, name = spec.partition(":")
    return cast(Callable[..., object], getattr(importlib.import_module(module), name))


@dataclass
class Ancestry:
    root: Path
    head: str | None
    known: dict[str, bool] = field(default_factory=lambda: {})

    def contains(self, commit: str) -> bool:
        if self.head is None:
            return True
        if commit not in self.known:
            self.known[commit] = git(self.root, "merge-base", "--is-ancestor", commit, self.head).returncode == 0
        return self.known[commit]


def polarity_of(trace: dict[str, Json]) -> str:
    mined = trace.get("mined")
    if isinstance(mined, dict) and mined.get("polarity") in ("positive", "negative"):
        return str(mined["polarity"])
    return "positive" if trace.get("outcome") == "ok" else "negative"


def stale(frs: dict[str, Json], current: dict[str, int]) -> str | None:
    changed: list[str] = []
    for fr, version in sorted(frs.items(), key=lambda item: fr_order(item[0])):
        if fr not in current:
            changed.append(f"{fr} is no longer in PRODUCT.md")
        elif current[fr] != version:
            changed.append(f"{fr} changed on purpose: version {version} to {current[fr]}")
    return "; ".join(changed) or None


def first_difference(trace: dict[str, Json], got: Outcome, recorder: Recorder) -> str | None:
    for kind in ("reads", "calls", "clock"):
        recorded = trace.get(kind)
        used = len(getattr(recorder, kind))
        total = len(recorded) if isinstance(recorded, list) else 0
        if used != total:
            return f"{kind}: the build used {used} of the trace's {total}"
    pairs: list[tuple[str, Json, Json]] = [
        ("outcome", trace.get("outcome"), got.status),
        ("error", trace.get("error"), got.error),
        ("result", trace.get("result"), got.result),
        ("stdout", trace.get("stdout"), got.stdout),
    ]
    for name, want, have in pairs:
        if not recorder.matcher.same(have, want):
            return f"{name}: the trace has {short(want)}, the build gave {short(have)}"
    return None


FR_KEY = re.compile(r"FR-\d+")
ENTRY_KEYS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "reads": (("source", "key"), ("value", "error")),
    "calls": (("tool", "args"), ("result", "error")),
    "clock": (("at",), ("at",)),
}


def too_deep(document: Json, limit: int = MAX_DEPTH + 10) -> bool:
    stack: list[tuple[Json, int]] = [(document, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return False


def malformed(trace: dict[str, Json]) -> str | None:
    if too_deep(cast(Json, trace)):
        return f"it is nested deeper than {MAX_DEPTH + 10} levels"
    if not isinstance(trace.get("inputs", {}), dict):
        return "inputs is not an object"
    for key in ("inputs", "reads", "calls", "clock", "outcome", "result", "stdout"):
        if key not in trace:
            return f"{key} is missing"
    frs = trace.get("frs", {})
    if not isinstance(frs, dict) or not all(
        FR_KEY.fullmatch(k) and isinstance(v, int) and not isinstance(v, bool) for k, v in frs.items()
    ):
        return "frs is not an object of FR versions"
    for kind, (required, either) in ENTRY_KEYS.items():
        entries = trace.get(kind, [])
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            return f"{kind} is not a list of objects"
        for index, entry in enumerate(cast(list[dict[str, Json]], entries), 1):
            label = f"{kind[:-1] if kind != 'clock' else kind} {index}"
            missing = [k for k in required if k not in entry]
            if missing:
                return f"{label} lacks {', '.join(missing)}"
            if not any(k in entry for k in either):
                return f"{label} has neither {' nor '.join(either)}"
            if kind != "clock" and all(k in entry for k in either):
                return f"{label} has both {' and '.join(either)}"
            if "error" in entry and not isinstance(entry["error"], str):
                return f"{label} error is not text"
            texts = [k for k in (*required, "error_type", "error_class", "error_status") if k in entry and k != "args"]
            if kind != "clock" and any(not isinstance(entry[k], str) for k in texts):
                return f"{label} has a field that is not text"
            if "step" in entry and (not isinstance(entry["step"], int) or isinstance(entry["step"], bool)):
                return f"{label} step is not a whole number"
            if "error_attrs" in entry and not isinstance(entry["error_attrs"], dict):
                return f"{label} error_attrs is not an object"
            if kind == "calls" and not isinstance(entry.get("args"), dict):
                return f"call {index} args is not an object"
    for index, entry in enumerate(cast(list[dict[str, Json]], trace.get("clock") or []), 1):
        try:
            datetime.fromisoformat(str(entry.get("at")))
        except ValueError:
            return f"clock {index} has no time"
    if trace.get("outcome") not in ("ok", "fail", "crash"):
        return f"outcome {trace.get('outcome')!r} is not ok, fail or crash"
    if trace.get("outcome") != "ok" and not isinstance(trace.get("error"), str):
        return "a failed run has no error text"
    if trace.get("error") is not None and not isinstance(trace.get("error"), str):
        return "error is not text"
    if not isinstance(trace.get("stdout", ""), str):
        return "stdout is not text"
    for key in ("started", "run", "build", "commit"):
        if key in trace and not isinstance(trace[key], str):
            return f"{key} is not text"
    if "redacted" in trace and not isinstance(trace["redacted"], dict):
        return "redacted is not an object"
    digests = trace.get("digests", {})
    if not isinstance(digests, dict) or not all(isinstance(v, str) for v in digests.values()):
        return "digests is not an object of text"
    if "key_id" in trace and not isinstance(trace["key_id"], str):
        return "key_id is not text"
    return None


def short(value: Json) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 160 else text[:159] + "…"


def replay_one(
    path: Path, current: dict[str, int], commands: dict[str, str], ancestry: Ancestry | None = None
) -> Result:
    trace = load(path)
    name = path.stem
    if trace is None:
        return Result(name, NOT_REPLAYABLE, "?", "?", [], "the file is not a JSON trace")
    command = str(trace.get("command", "?"))
    frs_raw = trace.get("frs")
    frs = cast(dict[str, Json], frs_raw) if isinstance(frs_raw, dict) else {}
    polarity = polarity_of(trace)
    result = Result(name, NOT_REPLAYABLE, command, polarity, sorted(frs, key=fr_order))
    if trace.get("format") != FORMAT:
        result.reason = f"format {trace.get('format')!r}, this build reads {FORMAT}"
        return result
    if trace.get("replayable") is False:
        result.reason = str(trace.get("why_not") or "the mined run kept no reads or calls")
        return result
    if (broken := malformed(trace)) is not None:
        result.reason = f"the trace body is malformed: {broken}"
        return result
    commit = trace.get("commit")
    if ancestry is not None and isinstance(commit, str) and commit and not ancestry.contains(commit):
        result.reason = f"recorded at {commit[:10]}, which this build does not contain (an unmerged branch)"
        return result
    if current and (why := stale(frs, current)) is not None:
        result.status, result.reason = RE_RECORD, why
        return result
    if command not in commands:
        result.reason = f"the build has no traced command {command!r} (pyproject [tool.traces.commands])"
        return result
    try:
        function = resolve(commands[command])
    except (Exception, SystemExit) as error:
        result.status = FAIL
        result.reason = f"{commands[command]} does not import: {type(error).__name__}: {error}"
        return result
    tape = {kind: cast(list[dict[str, Json]], trace.get(kind) or []) for kind in ("reads", "calls", "clock")}
    base = replay_base(trace)
    redactor = Redactor(base=base)
    recorder = Recorder(redactor=redactor, tape=tape)
    recorder.matcher.served = served(trace)
    recorder.matcher.base = base
    key = trace_key(create=False)
    if key is not None and trace.get("key_id") == key_id(key):
        recorder.matcher.key = key
        recorder.matcher.digests = cast(dict[str, str], trace.get("digests") or {})
        recorder.matcher.origin = redactor.origin
    inputs = cast(dict[str, Json], trace.get("inputs") or {})
    beyond = False
    try:
        got = execute(function, recorder, inputs)
        difference = first_difference(trace, got, recorder)
    except Diverged as error:
        got, difference, beyond = None, str(error), error.beyond
    result.side_effects = recorder.side_effects
    difference = redactor.text(difference) if difference is not None else None
    if difference is None:
        result.status = PASS
    elif polarity == "positive" or not moved_on(trace, got, beyond, recorder):
        result.status, result.reason = FAIL, difference
    else:
        result.status = CHANGED
        result.reason = f"the build no longer repeats this recorded {trace.get('outcome')}: {difference}"
    return result


def replay_base(trace: dict[str, Json]) -> int:
    numbers = [int(m[0][1:-1].rsplit("-", 1)[1]) for m in PLACEHOLDER.finditer(flatten(trace))]
    base = REPLAY_BASE
    while numbers and max(numbers) >= base:
        base *= 10
    return base


def served(trace: dict[str, Json]) -> set[str]:
    given: list[Json] = [trace.get("inputs")]
    for entry in cast(list[dict[str, Json]], trace.get("reads") or []):
        given += [entry.get("value"), entry.get("error")]
    for entry in cast(list[dict[str, Json]], trace.get("calls") or []):
        given += [entry.get("result"), entry.get("error")]
    return set(PLACEHOLDER.findall(flatten(cast(Json, given))))


def moved_on(trace: dict[str, Json], got: Outcome | None, beyond: bool, recorder: Recorder) -> bool:
    if got is None:
        return beyond and all(
            len(getattr(recorder, kind)) >= len(trace_list(trace, kind)) for kind in ("reads", "calls", "clock")
        )
    if got.status == "crash" and trace.get("outcome") != "crash":
        return False
    for kind in ("reads", "calls", "clock"):
        recorded = trace.get(kind)
        if got.status != "ok" and len(getattr(recorder, kind)) < (len(recorded) if isinstance(recorded, list) else 0):
            return False
    return got.status == "ok" or got.error != trace.get("error")


def trace_list(trace: dict[str, Json], kind: str) -> list[Json]:
    entries = trace.get(kind)
    return entries if isinstance(entries, list) else []


def replay(
    folder: Path,
    current: dict[str, int],
    commands: dict[str, str],
    sample: int | None = None,
    root: Path | None = None,
) -> Summary:
    paths = sorted(p for p in folder.rglob("*.json") if p.is_file()) if folder.is_dir() else []
    corpus = len(paths)
    if sample is not None and corpus > sample:
        paths = sorted(random.SystemRandom().sample(paths, sample))
    base = root or project_root()
    ancestry = Ancestry(base, source_commit(base))
    return Summary([replay_one(path, current, commands, ancestry) for path in paths], corpus)
