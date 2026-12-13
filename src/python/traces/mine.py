import json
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
    base: dict[str, Json] = {
        "format": FORMAT,
        "run": item.name,
        "command": item.command,
        "started": item.started,
        "build": "mined",
        "frs": frs,
        "mined": {"polarity": item.polarity, "why": redactor.text(item.why)},
    }
    if item.trace is None:
        base["replayable"] = False
        base["why_not"] = redactor.text(item.why_not or "the run kept no reads or calls")
        base["outcome"] = "ok" if item.polarity == "positive" else "fail"
        base["redacted"] = cast(dict[str, Json], dict(redactor.counts))
        return base
    body = cast(dict[str, Json], plain(item.trace))
    for key in TRACE_FIELDS:
        value = body.get(key)
        base[key] = redactor.value(value, "") if key != "outcome" else value
    base["redacted"] = cast(dict[str, Json], dict(redactor.counts))
    return base


def mine(source: Path, adapter: Callable[[Path], Iterable[Mined | dict[str, Any]]], out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    seen: set[str] = set()
    for found in adapter(source):
        item = found if isinstance(found, Mined) else Mined(**found)
        if item.name in seen:
            raise ValueError(f"the adapter yielded {item.name} twice")
        seen.add(item.name)
        path = out / f"{Redactor(names=[]).text(item.name).replace('/', '_')}.json"
        path.write_text(json.dumps(document(item), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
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
