import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from traces.record import FORMAT, fr_id, plain
from traces.redact import Json, Redactor
from traces.replay import fr_order, load, polarity_of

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
        empty: dict[str, Json] = {"inputs": {}, "reads": [], "calls": [], "clock": []}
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
    return base


def mine(source: Path, adapter: Callable[[Path], Iterable[Mined | dict[str, Any]]], out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        found = load(old)
        if found is not None and found.get("build") == "mined":
            old.unlink()
    written: list[Path] = []
    seen: set[str] = set()
    for index, found in enumerate(adapter(source), 1):
        item = found if isinstance(found, Mined) else Mined(**found)
        if item.name in seen:
            raise ValueError(f"the adapter yielded run {index} under a name it already used")
        seen.add(item.name)
        made = document(item)
        slug = re.sub(r"[^\w.-]+", "_", str(made["run"])).strip("_")[:80] or "run"
        path = out / f"{index:05d}-{slug}.json"
        path.write_text(json.dumps(made, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written


def report(folder: Path) -> list[str]:
    paths = sorted(folder.rglob("*.json")) if folder.is_dir() else []
    traces = [t for t in (load(p) for p in paths) if t is not None]
    replayable = [t for t in traces if t.get("replayable") is not False and t.get("format") == FORMAT]
    reasons = Counter(
        str(t.get("why_not") if t.get("format") == FORMAT else f"format {t.get('format')!r}")
        for t in traces
        if t not in replayable
    )
    polarity = Counter(polarity_of(t) for t in traces)
    per_fr: dict[str, Counter[str]] = {}
    for trace in traces:
        frs = trace.get("frs")
        for fr in cast(dict[str, Json], frs) if isinstance(frs, dict) else {"no FR": 0}:
            per_fr.setdefault(fr, Counter())["replayable" if trace in replayable else "not"] += 1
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
