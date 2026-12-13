import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from traces.record import FORMAT, fr_id, plain
from traces.redact import PLACEHOLDER, Json, Redactor, flatten, key_id, trace_key
from traces.replay import fr_order, load, malformed, polarity_of

TRACE_FIELDS = ("inputs", "reads", "calls", "clock", "outcome", "result", "stdout", "error")


@dataclass
class Mined:
    name: str
    command: str
    polarity: str
    why: str
    frs: dict[str, int] = field(default_factory=lambda: {})
    trace: dict[str, object] | None = None
    why_not: str | None = None
    started: str = ""


def document(item: Mined) -> dict[str, Json]:
    redactor = Redactor()
    frs: dict[str, Json] = {fr_id(fr): version for fr, version in item.frs.items()}
    body = cast(dict[str, Json], plain(item.trace)) if item.trace is not None else {}
    fields = {key: redactor.value(body.get(key), "") for key in TRACE_FIELDS if key != "outcome" and key in body}
    base: dict[str, Json] = {
        "format": FORMAT,
        "run": redactor.label(item.name),
        "command": item.command,
        "started": item.started,
        "build": "mined",
        "frs": frs,
        "mined": {"polarity": item.polarity, "why": redactor.label(item.why)},
    }
    if item.trace is None:
        base["replayable"] = False
        base["why_not"] = redactor.label(item.why_not or "the run kept no reads or calls")
        base["outcome"] = "ok" if item.polarity == "positive" else "fail"
    else:
        empty: dict[str, Json] = {"inputs": {}, "reads": [], "calls": [], "clock": [], "stdout": ""}
        for key in TRACE_FIELDS:
            base[key] = body.get(key) if key == "outcome" else fields.get(key, empty.get(key))
    for key in ("run", "mined", "why_not", *TRACE_FIELDS):
        if key in base and key != "outcome":
            base[key] = redactor.value(base[key])
    base["run"] = redactor.label(item.name)
    if "why_not" in base:
        base["why_not"] = redactor.label(item.why_not or "the run kept no reads or calls")
    base["mined"] = {"polarity": item.polarity, "why": redactor.label(item.why)}
    base["redacted"] = cast(dict[str, Json], dict(redactor.counts))
    key = trace_key(create=True)
    if key is not None:
        base["key_id"] = key_id(key)
        base["digests"] = cast(dict[str, Json], redactor.digests(key, PLACEHOLDER.findall(flatten(cast(Json, base)))))
    return base


def mine(source: Path, adapter: Callable[[Path], Iterable[Mined | dict[str, Any]]], out: Path) -> list[Path]:
    made: list[tuple[str, dict[str, Json]]] = []
    seen: set[str] = set()
    for index, found in enumerate(adapter(source), 1):
        item = found if isinstance(found, Mined) else Mined(**found)
        if item.name in seen:
            raise ValueError(f"the adapter yielded run {index} under a name it already used; nothing was written")
        seen.add(item.name)
        case = document(item)
        slug = re.sub(r"[^\w.-]+", "_", str(case["run"])).strip("_")[:80] or "run"
        made.append((f"{index:05d}-{slug}.json", case))
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        found = load(old)
        if found is not None and found.get("build") == "mined":
            old.unlink()
    written: list[Path] = []
    for name, case in made:
        path = out / name
        path.write_text(json.dumps(case, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written


def blocker(trace: dict[str, Json]) -> str | None:
    if trace.get("format") != FORMAT:
        return f"format {trace.get('format')!r}, this build reads {FORMAT}"
    if trace.get("replayable") is False:
        return str(trace.get("why_not") or "the mined run kept no reads or calls")
    broken = malformed(trace)
    return f"the trace body is malformed: {broken}" if broken is not None else None


def report(folder: Path) -> list[str]:
    paths = sorted(folder.rglob("*.json")) if folder.is_dir() else []
    loaded = [load(p) for p in paths]
    unread: dict[str, Json] = {"format": None, "outcome": "?"}
    traces = [t if t is not None else dict(unread) for t in loaded]
    why = [blocker(t) if t is not None else "the file is not a JSON trace" for t in loaded]
    replayable = [t for t, reason in zip(traces, why, strict=True) if reason is None]
    ok = {id(t) for t in replayable}
    reasons = Counter(re.sub(r"<(\w+)-\d+>", r"<\1>", reason) for reason in why if reason is not None)
    polarity = Counter(polarity_of(t) for t in traces)
    per_fr: dict[str, Counter[str]] = {}
    for trace in traces:
        frs = trace.get("frs")
        for fr in cast(dict[str, Json], frs) if isinstance(frs, dict) else {"no FR": 0}:
            per_fr.setdefault(fr, Counter())["replayable" if id(trace) in ok else "not"] += 1
    lines = [
        f"runs: {len(traces)} | replayable={len(replayable)} not-replayable={len(traces) - len(replayable)}"
        f" | positive={polarity.get('positive', 0)} negative={polarity.get('negative', 0)}",
        *[
            f"{fr}: replayable={per_fr[fr].get('replayable', 0)} not={per_fr[fr].get('not', 0)}"
            for fr in sorted(per_fr, key=fr_order)
        ],
    ]
    if reasons:
        lines += ["not replayable, by reason:", *[f"  {n}x {reason}" for reason, n in reasons.most_common()]]
    return lines
