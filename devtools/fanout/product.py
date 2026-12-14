"""PRODUCT.md feature requests, parsed once into types (directive 29).

An FR is a heading `### FR-NNN: <title>` followed by field lines until the next heading:

    - **Outcome:** <one sentence>
    - **Acceptance:**
      - <checkable condition>
    - **Depends:** FR-001, FR-004 | none
    - **Touches:** `src/search/**`, `tests/e2e/test_search.py`
    - **Status:** proposed | in progress | done | dropped

Bold and list marks are optional. Fenced code (the format example) is skipped. An FR whose number is still
`FR-NNN` has not been allocated by `land` yet and is not an FR. A missing or malformed `Depends:` or `Touches:`
is None, never an empty set: absence holds the FR out (directive 19).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HEADING = re.compile(r"^(#{1,6})\s+FR-(\d+)\b\s*[:.—-]?\s*(.*?)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
STATUSES = ("proposed", "in progress", "done", "dropped")
FIELDS = ("outcome", "acceptance", "depends", "touches", "status")
# `- **Depends:** x`, `**Depends**: x`, `Depends: x`: bold closes right at the colon, so a value like `**/*.md` stays.
FIELD = re.compile(r"^([A-Za-z]+)(?:\*\*|__)?:(?:\*\*|__)?\s*(.*)$")
FR_ID = re.compile(r"FR-(\d+)")


@dataclass(frozen=True)
class FR:
    number: int
    title: str
    status: str
    outcome: str
    acceptance: tuple[str, ...]
    depends: tuple[int, ...] | None
    touches: tuple[str, ...] | None
    problems: tuple[str, ...] = field(default=())

    @property
    def id(self) -> str:
        return f"FR-{self.number:03d}"

    @property
    def slug(self) -> str:
        words = re.findall(r"[a-z0-9]+", self.title.lower())
        slug = "-".join(words)[:40].rstrip("-")
        return slug or "work"

    @property
    def branch(self) -> str:
        return f"work/fr-{self.number:03d}-{self.slug}"


def fr_id(number: int) -> str:
    return f"FR-{number:03d}"


def _field(line: str) -> tuple[str, str] | None:
    match = FIELD.match(line.strip().lstrip("-*+ "))
    if match is None or match.group(1).lower() not in FIELDS:
        return None
    return match.group(1).lower(), match.group(2).strip()


def _depends(value: str) -> tuple[int, ...] | None:
    tokens = [t for t in re.split(r"[\s,;]+", value.replace("`", "")) if t]
    if [t.lower() for t in tokens] == ["none"]:
        return ()
    numbers: list[int] = []
    for token in tokens:
        match = FR_ID.fullmatch(token)
        if match is None:
            return None
        numbers.append(int(match.group(1)))
    return tuple(numbers) or None


def _touches(value: str) -> tuple[str, ...] | None:
    globs = [g.strip().strip("`").strip() for g in re.split(r"[,\s]+", value) if g.strip().strip("`").strip()]
    return tuple(globs) or None


def _build(number: int, title: str, raw: dict[str, list[str]]) -> FR:
    problems: list[str] = []
    depends = _depends(" ".join(raw["depends"])) if "depends" in raw else None
    touches = _touches(" ".join(raw["touches"])) if "touches" in raw else None
    if depends is None:
        problems.append("missing Depends:" if "depends" not in raw else "malformed Depends: (FR ids or none)")
    if touches is None:
        problems.append("missing Touches:")
    items: list[str] = []
    for line in raw.get("acceptance", []):
        text = line.strip()
        if items and not text.startswith(("- ", "* ", "+ ")) and line.startswith((" ", "\t")):
            items[-1] = f"{items[-1]} {text}"
        elif text.lstrip("-*+ ").strip():
            items.append(text.lstrip("-*+ ").strip())
    acceptance = tuple(items)
    if not acceptance:
        problems.append("missing Acceptance:")
    first = raw.get("status", [""])[0].strip().lower() if raw.get("status") else ""
    status = next((s for s in STATUSES if first.startswith(s)), first)
    return FR(
        number=number,
        title=title,
        status=status,
        outcome=" ".join(" ".join(raw.get("outcome", [])).split()),
        acceptance=acceptance,
        depends=depends,
        touches=touches,
        problems=tuple(problems),
    )


def parse(text: str) -> list[FR]:
    frs: list[FR] = []
    current: tuple[int, str, dict[str, list[str]]] | None = None
    key: str | None = None
    in_fence = False

    def close() -> None:
        if current is not None:
            frs.append(_build(*current))

    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.lstrip().startswith("#"):
            close()
            current, key = None, None
            heading = HEADING.match(line.strip())
            if heading:
                current = (int(heading.group(2)), heading.group(3), {})
            continue
        if current is None:
            continue
        found = None if line.startswith((" ", "\t")) else _field(line)
        if found is not None:
            key = found[0]
            current[2].setdefault(key, [])
            if found[1]:
                current[2][key].append(found[1])
        elif key is not None and line.strip():
            current[2][key].append(line)
    close()
    return frs
