"""The ready set: which proposed FRs start now (directive 29). Pure: data in, plan out.

An FR is ready when all of these hold, taken lowest FR first:
- its status on main is `proposed` and it has no live `work/fr-NNN-*` branch (local or on the remote);
- it declares `Depends:`, `Touches:` and Acceptance lines (absence holds it out, directive 19);
- every FR it depends on is `done`;
- its `Touches:` overlap no in-flight FR's and no lower-numbered ready FR's;
- a session is free: `[fanout] sessions` in budgets.toml, minus the FRs in flight.

Globs overlap when one's literal prefix (before the first wildcard) is a prefix of the other's. A glob whose
prefix cannot be read (empty, absolute, `..`, negated, escaped) overlaps everything, and so does an in-flight
FR whose `Touches:` main does not hold: undecidable counts as overlap. `Touches:` are declared, not derived
from imports, since an end-to-end test imports nothing it covers (directive 23).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from fanout.product import FR, fr_id

WILDCARDS = "*?[{"
WORK_BRANCH = re.compile(r"^work/fr-(\d+)(?:-|$)")


def literal_prefix(glob: str) -> str | None:
    """The part before the first wildcard, or None when the glob cannot be read as a repo path."""
    g = glob.strip().removeprefix("./")
    if not g or g.startswith(("/", "!", "~")) or "\\" in g or ".." in g.split("/"):
        return None
    cut = next((i for i, c in enumerate(g) if c in WILDCARDS), len(g))
    return g[:cut]


def globs_overlap(a: str, b: str) -> bool:
    pa, pb = literal_prefix(a), literal_prefix(b)
    if pa is None or pb is None:
        return True
    return pa.startswith(pb) or pb.startswith(pa)


def first_overlap(a: tuple[str, ...] | None, b: tuple[str, ...] | None) -> str | None:
    """The first overlapping pair as text, or None when the two sets are disjoint."""
    if a is None or b is None:
        return "Touches: undeclared"
    return next((f"{x} vs {y}" for x in a for y in b if globs_overlap(x, y)), None)


def matches(glob: str, path: str) -> bool:
    """Whether a repo-relative path falls under a Touches: glob. An unreadable glob matches nothing."""
    if literal_prefix(glob) is None:
        return False
    g = glob.strip().removeprefix("./")
    if g.endswith("/"):
        g += "**"
    if not any(c in WILDCARDS for c in g):
        return path == g or path.startswith(g + "/")
    out: list[str] = []
    i = 0
    while i < len(g):
        if g.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif g.startswith("**", i):
            out.append(".*")
            i += 2
        elif g[i] == "*":
            out.append("[^/]*")
            i += 1
        elif g[i] == "?":
            out.append("[^/]")
            i += 1
        elif g[i] == "[" and (end := g.find("]", i + 1)) > i:
            body = g[i + 1 : end]
            out.append("[" + ("^" + body[1:] if body.startswith("!") else body) + "]")
            i = end + 1
        elif g[i] == "{" and (end := g.find("}", i + 1)) > i:
            out.append("(?:" + "|".join(re.escape(part) for part in g[i + 1 : end].split(",")) + ")")
            i = end + 1
        else:
            out.append(re.escape(g[i]))
            i += 1
    return re.fullmatch("".join(out), path) is not None


@dataclass(frozen=True)
class InFlight:
    number: int
    branch: str


def in_flight(branches: list[str]) -> list[InFlight]:
    """Live work/fr-* branches, one per FR number, from local and remote branch names (remote prefix stripped)."""
    seen: dict[int, InFlight] = {}
    for name in branches:
        match = WORK_BRANCH.match(name)
        if match and int(match.group(1)) not in seen:
            seen[int(match.group(1))] = InFlight(int(match.group(1)), name)
    return sorted(seen.values(), key=lambda f: f.number)


@dataclass(frozen=True)
class Plan:
    ready: tuple[FR, ...]
    held: tuple[tuple[str, str], ...]
    flying: tuple[InFlight, ...]
    cap: int | None
    proposed: int
    absent: int

    def lines(self) -> list[str]:
        cap = "unset" if self.cap is None else str(self.cap)
        out = [
            (
                f"fanout: {self.proposed} proposed, {len(self.ready)} ready, {len(self.held)} held "
                f"({self.absent} for a missing field); {len(self.flying)} in flight; cap {cap} sessions"
            )
        ]
        out += [f"in flight {fr_id(f.number)}: {f.branch}" for f in self.flying]
        out += [f"ready {fr.id}: {fr.branch} touches {', '.join(fr.touches or ())}" for fr in self.ready]
        out += [f"held {fid}: {reason}" for fid, reason in self.held]
        return out


def select(frs: list[FR], branches: list[str], cap: int | None) -> Plan:
    by_number = {fr.number: fr for fr in frs}
    flying = in_flight(branches)
    flying_numbers = {f.number for f in flying}
    slots = None if cap is None else max(cap - len(flying), 0)
    ready: list[FR] = []
    held: list[tuple[str, str]] = []
    absent = 0
    queued = sorted((fr for fr in frs if fr.status == "proposed"), key=lambda fr: fr.number)
    for fr in queued:
        if fr.number in flying_numbers:
            continue
        if fr.problems:
            absent += 1
            held.append((fr.id, "; ".join(fr.problems)))
            continue
        waiting = [
            f"{fr_id(d)} ({by_number[d].status or 'no status'})"
            if d in by_number
            else f"{fr_id(d)} (not in PRODUCT.md)"
            for d in fr.depends or ()
            if d not in by_number or by_number[d].status != "done"
        ]
        if waiting:
            held.append((fr.id, f"depends on {', '.join(waiting)}, not done"))
            continue
        clash = next(
            (
                (f, pair)
                for f in flying
                if (pair := first_overlap(fr.touches, by_number[f.number].touches if f.number in by_number else None))
            ),
            None,
        )
        if clash:
            held.append((fr.id, f"Touches: overlap in-flight {clash[0].branch} ({clash[1]})"))
            continue
        lower = next(((r, pair) for r in ready if (pair := first_overlap(fr.touches, r.touches))), None)
        if lower:
            held.append((fr.id, f"Touches: overlap ready {lower[0].id} ({lower[1]})"))
            continue
        if slots is None:
            held.append((fr.id, "no [fanout] sessions in budgets.toml: no session is free"))
            continue
        if len(ready) >= slots:
            held.append((fr.id, f"over cap: {cap} sessions, {len(flying)} in flight, {len(ready)} starting"))
            continue
        ready.append(fr)
    return Plan(tuple(ready), tuple(held), tuple(flying), cap, len(queued), absent)
