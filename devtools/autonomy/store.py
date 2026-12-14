from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

from autonomy.transcript import Event, Signals, events_from_records, read_records, session_files

WORKSPACE = Path.home() / "workspace"
DEFAULT_DATA = WORKSPACE / "autonomy-data"
DEFAULT_ROOT = Path.home() / ".claude" / "projects"


def data_home() -> Path:
    return Path(os.environ.get("AUTONOMY_DATA", DEFAULT_DATA))


def events_path(data: Path) -> Path:
    return data / "events.jsonl"


def load_events(data: Path) -> list[dict[str, Any]]:
    path = events_path(data)
    if not path.exists():
        return []
    return [cast(dict[str, Any], json.loads(line)) for line in path.read_text().splitlines() if line.strip()]


def _load_cursor(data: Path) -> dict[str, list[float]]:
    path = data / "cursor.json"
    return cast(dict[str, list[float]], json.loads(path.read_text())) if path.exists() else {}


def extract(root: Path, data: Path, signals: Signals, full: bool = False) -> tuple[int, int]:
    data.mkdir(parents=True, exist_ok=True)
    cursor = {} if full else _load_cursor(data)
    seen = {str(e["id"]) for e in load_events(data)}
    scanned = 0
    added: list[Event] = []
    for path in session_files(root):
        stat = path.stat()
        mark = [float(stat.st_size), stat.st_mtime]
        if cursor.get(str(path)) == mark:
            continue
        scanned += 1
        for event in events_from_records(read_records(path), signals):
            if event.id not in seen:
                seen.add(event.id)
                added.append(event)
        cursor[str(path)] = mark
    added.sort(key=lambda e: e.ts)
    with events_path(data).open("a") as handle:
        for event in added:
            handle.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
    (data / "cursor.json").write_text(json.dumps(cursor))
    return scanned, len(added)
