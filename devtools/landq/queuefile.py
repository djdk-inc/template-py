"""The queue file: one `<branch> <live-eval command or ->` per line; blank lines and # comments are skipped."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    branch: str
    live: str | None


def parse(text: str) -> list[Entry]:
    entries: list[Entry] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        branch, _, rest = line.partition(" ")
        command = rest.strip()
        entries.append(Entry(branch, None if command in ("", "-") else command))
    return entries
