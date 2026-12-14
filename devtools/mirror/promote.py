"""mirror promote: a new version enters the approved set only after its cooldown and checks (PRODUCT.md FR-4).

    mirror promote LOCK... [--override NAME==VERSION:REASON] [--dry-run] [--days N]

Change a dependency in a repo, regenerate its lock, then promote the lock: every entry the approved set lacks, or
whose hashes it lacks, is the closure to approve. Each one must be in its registry, not yanked, free of advisories and
malware reports, served with exactly the hashes the lock records, and every file the lock names at least 7 days old.
One failure refuses the whole closure and writes nothing; a dry run then still lists what would be approved, so a mixed
lock shows both sides. `--override NAME==VERSION:REASON` lets David keep one version refused only for its cooldown or
an advisory, with a reason that is not empty; the reason and what it overrode are recorded on the version. Malware, a
yanked version, a version the registry no longer serves and a lock hash the registry does not serve are never lifted.
The 7-day cooldown is policy: `--days` may only raise it.

Advisories: PyPI's JSON API (OSV data, `MAL-` ids are malware) and npm's bulk advisory endpoint (an advisory titled
"Malware in" or "Malicious Package in", or tagged CWE-506, counts as malware). A version its registry no longer serves is refused, since registries pull malware.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from mirror import Approval, Key, advisory_id, entries_of, is_malware, npm_bulk, npm_matches

COOLDOWN_DAYS = 7
LIFTABLE = ("published ", "advisory ")


@dataclass(frozen=True)
class Release:
    served: bool
    uploaded: Mapping[str, datetime] = field(default_factory=lambda: dict[str, datetime]())
    yanked: str | None = None
    advisories: Sequence[str] = ()
    malware: Sequence[str] = ()


Registry = Callable[[Key], Release]


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def fetch(url: str) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return cast(dict[str, Any], json.load(response))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def pypi_release_of(data: Mapping[str, Any] | None) -> Release:
    if data is None:
        return Release(served=False)
    files = cast(list[dict[str, Any]], data.get("urls", []))
    uploaded = {f"sha256:{f['digests']['sha256']}": when(str(f["upload_time_iso_8601"])) for f in files}
    yanked = next((str(f.get("yanked_reason") or "no reason given") for f in files if f.get("yanked")), None)
    vulns = [v for v in cast(list[dict[str, Any]], data.get("vulnerabilities", [])) if not v.get("withdrawn")]
    ids = sorted(str(v["id"]) for v in vulns)
    malware = [i for i in ids if i.startswith("MAL-")]
    return Release(True, uploaded, yanked, [i for i in ids if i not in malware], malware)


def pypi_release(k: Key) -> Release:
    return pypi_release_of(fetch(f"https://pypi.org/pypi/{k[1]}/{k[2]}/json"))


def npm_release_of(k: Key, data: Mapping[str, Any] | None, bulk: Mapping[str, list[dict[str, Any]]]) -> Release:
    versions = cast(dict[str, dict[str, Any]], (data or {}).get("versions", {}))
    if data is None or k[2] not in versions:
        return Release(served=False)
    integrity = str(cast(dict[str, Any], versions[k[2]].get("dist", {})).get("integrity", ""))
    published = when(str(cast(dict[str, str], data.get("time", {}))[k[2]]))
    found = npm_matches([k], bulk).get(k, [])
    malware = sorted({advisory_id(a) for a in found if is_malware(a)})
    advisories = sorted({advisory_id(a) for a in found} - set(malware))
    return Release(True, {integrity: published}, None, advisories, malware)


def npm_release(k: Key) -> Release:
    data = fetch(f"https://registry.npmjs.org/{urllib.parse.quote(k[1], safe='@')}")
    return npm_release_of(k, data, npm_bulk([k]) if data is not None else {})


def registry(k: Key) -> Release:
    return pypi_release(k) if k[0] == "pypi" else npm_release(k)


def refusals(hashes: frozenset[str], release: Release, now: datetime, days: int) -> list[str]:
    if not release.served:
        return ["not served by its registry (pulled or never published)"]
    found: list[str] = []
    if release.yanked:
        found.append(f"yanked: {release.yanked}")
    if release.malware:
        found.append(f"malware report {', '.join(release.malware)}")
    if release.advisories:
        found.append(f"advisory {', '.join(release.advisories)}")
    unknown = sorted(hashes - set(release.uploaded))
    if unknown:
        found.append(f"lock hash not served by the registry: {', '.join(unknown)}")
    times = [release.uploaded[h] for h in hashes if h in release.uploaded]
    if times and now - max(times) < timedelta(days=days):
        newest = max(times)
        found.append(f"published {newest.date().isoformat()}, under the {days}-day cooldown")
    return found


def promote(
    paths: Sequence[Path],
    approved: dict[Key, Approval],
    overrides: Mapping[str, str],
    lookup: Registry,
    now: datetime,
    days: int = COOLDOWN_DAYS,
) -> tuple[list[str], list[Key], list[Key]]:
    if days < COOLDOWN_DAYS:
        return (
            [f"--days {days} is under the {COOLDOWN_DAYS}-day cooldown, which is policy; --days only raises it"],
            [],
            [],
        )
    problems = [
        f"override {name} gives no reason; say why it is kept" for name, why in overrides.items() if not why.strip()
    ]
    entries, found = entries_of(paths)
    problems += found
    closure: dict[Key, frozenset[str]] = {}
    for entry in entries:
        k = (entry.ecosystem, entry.name, entry.version)
        known = approved.get(k)
        if known is None or not entry.hashes <= known.hashes:
            closure[k] = closure.get(k, frozenset()) | entry.hashes
    kept: dict[Key, dict[str, Any] | None] = {}
    for k, hashes in sorted(closure.items()):
        release = lookup(k)
        reasons = refusals(hashes, release, now, days)
        reason = overrides.get(f"{k[1]}=={k[2]}", "").strip()
        fixed = [r for r in reasons if not r.startswith(LIFTABLE)]
        if reasons and reason and fixed:
            problems.append(
                f"refused {k[1]} {k[2]} ({k[0]}): {'; '.join(reasons)}; an override cannot lift {'; '.join(fixed)}"
            )
        elif reasons and not reason:
            problems.append(f"refused {k[1]} {k[2]} ({k[0]}): {'; '.join(reasons)}")
        elif reasons:
            ids = sorted([*release.advisories, *release.malware])
            kept[k] = {"advisories": ids, "reason": reason, "overrode": reasons, "at": now.date().isoformat()}
        else:
            kept[k] = None
    passing = sorted(kept)
    if problems:
        return problems, [], passing
    for k, hashes in closure.items():
        item = approved.setdefault(k, Approval(*k))
        item.hashes |= hashes
        if kept[k] is not None:
            item.accepted = kept[k]
    return [], sorted(closure), passing


def now_utc() -> datetime:
    return datetime.now(UTC)
