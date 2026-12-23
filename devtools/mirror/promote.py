"""mirror promote: a version enters the approved set when its checks pass, with no human step (PRODUCT.md FR-4).

    mirror promote LOCK... [--dry-run]

Change a dependency in a repo, regenerate its lock (uv and bun resolve to the newest stable version the constraints
allow), then promote the lock: every entry the approved set lacks, or whose hashes it lacks, is the closure to approve.
Each one must be in its registry, not yanked, free of advisories and malware reports, and served with exactly the hashes
the lock records. There is no age hold and no override: a version that passes is approved, a version that fails is
refused with the failed check named, and the lock is moved off it (exclude that version and relock). One failure
refuses the whole closure and writes nothing; a dry run then still lists what would be approved, so a mixed lock shows
both sides.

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
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from mirror import Approval, Key, advisory_id, entries_of, is_malware, npm_bulk, npm_matches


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


def refusals(hashes: frozenset[str], release: Release) -> list[str]:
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
    return found


def promote(
    paths: Sequence[Path],
    approved: dict[Key, Approval],
    lookup: Registry,
) -> tuple[list[str], list[Key], list[Key]]:
    entries, problems = entries_of(paths)
    closure: dict[Key, frozenset[str]] = {}
    for entry in entries:
        k = (entry.ecosystem, entry.name, entry.version)
        known = approved.get(k)
        if known is None or not entry.hashes <= known.hashes:
            closure[k] = closure.get(k, frozenset()) | entry.hashes
    passing: list[Key] = []
    for k, hashes in sorted(closure.items()):
        reasons = refusals(hashes, lookup(k))
        if reasons:
            problems.append(f"refused {k[1]} {k[2]} ({k[0]}): {'; '.join(reasons)}")
        else:
            passing.append(k)
    if problems:
        return problems, [], passing
    for k, hashes in closure.items():
        approved.setdefault(k, Approval(*k)).hashes |= hashes
    return [], sorted(closure), passing
