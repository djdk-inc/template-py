"""mirror: every dependency comes from one approved set (PRODUCT.md FR-3).

    mirror check [ROOT]          first fixes any flagged package (remedy, FR-32); then every uv.lock, bun.lock and package-lock.json under ROOT names only approved
                                 versions and hashes from an approved registry; an entry from a path, directory,
                                 URL, file:, link:, tarball or git source is refused, except the project itself and
                                 its workspace members; every uv.lock file (sdist and each wheel) must come from
                                 files.pythonhosted.org with a hash, and a binary bun.lockb is refused
    mirror seed LOCK...          build approved.jsonl from these locks, refusing any version with a known advisory
    mirror scan                  look up every approved version's advisories again; red on any advisory
    mirror promote LOCK...       approve what these locks add once advisory, malware, yank and hash checks pass,
                                 all or nothing, with no age hold and no override (mirror/promote.py); the new
                                 approvals go to the repo's own mirror-approved.jsonl, committed with its lock
    mirror pins [ROOT]           no unlocked install, unpinned image or tag-only Action in any tracked file
                                 (mirror/pins.py)

The approved set is `mirror/approved.jsonl`, shipped inside the installed tool, so a repo's gate checks against the
set of the devtools version it has installed. One JSON record per package version:

    {"ecosystem": "pypi", "name": "requests", "version": "2.34.2", "hashes": ["sha256:..."]}

No advisory is ever accepted: a version with one is upgraded to the fixed stable version, and where no fix exists
it is pulled from the approved set and the owner is told (decision 4, owner, voice, 2026-12-22). Advisories come
from PyPI's JSON API (OSV data) and npm's bulk advisory endpoint.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

APPROVED = Path(__file__).resolve().parent / "approved.jsonl"
REPO_APPROVED = "mirror-approved.jsonl"
SKIPPED_DIRS = {".git", "node_modules", ".venv", "work", "__pycache__"}
LOCK_NAMES = ("uv.lock", "bun.lock", "package-lock.json")


@dataclass(frozen=True)
class Locked:
    ecosystem: str
    name: str
    version: str
    hashes: frozenset[str]
    lock: str


@dataclass
class Approval:
    ecosystem: str
    name: str
    version: str
    hashes: set[str] = field(default_factory=lambda: set[str]())

    def record(self) -> dict[str, Any]:
        return {
            "ecosystem": self.ecosystem,
            "name": self.name,
            "version": self.version,
            "hashes": sorted(self.hashes),
        }


Key = tuple[str, str, str]
Advisories = Callable[[Sequence[Key]], dict[Key, list[str]]]


def normalized(ecosystem: str, name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "pypi" else name


def key(ecosystem: str, name: str, version: str) -> Key:
    return (ecosystem, normalized(ecosystem, name), version)


REGISTRIES = {"https://pypi.org/simple", "https://registry.npmjs.org"}
REGISTRY_FILES = ("https://files.pythonhosted.org/", "https://registry.npmjs.org/")
PYPI_FILES = REGISTRY_FILES[0]
BINARY_BUN = "bun.lockb"


def file_problems(package: dict[str, Any], where: str) -> list[str]:
    files = [cast(dict[str, Any], package["sdist"])] if "sdist" in package else []
    files += cast(list[dict[str, Any]], package.get("wheels", []))
    found: list[str] = []
    for item in files:
        url = str(item.get("url") or where)
        label = f"{normalized('pypi', str(package['name']))} {package.get('version')} file {url}"
        host = url.split("://", 1)[-1].split("/", 1)[0]
        if not url.startswith(PYPI_FILES):
            found.append(f"{label} comes from {host or 'nowhere recorded'}, not files.pythonhosted.org")
        elif "hash" not in item:
            found.append(f"{label} has no recorded hash")
    return found


def hashes_of(package: dict[str, Any]) -> frozenset[str]:
    files = [cast(dict[str, Any], package["sdist"])] if "sdist" in package else []
    files += cast(list[dict[str, Any]], package.get("wheels", []))
    return frozenset(str(f["hash"]) for f in files if "hash" in f)


def own_package(kind: str, where: str, name: str, members: set[str]) -> bool:
    return kind in {"editable", "virtual"} and (where == "." or name in members)


def uv_entries(lock: Path) -> tuple[list[Locked], list[str]]:
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    members = {
        normalized("pypi", str(m))
        for m in cast(list[Any], cast(dict[str, Any], data.get("manifest", {})).get("members", []))
    }
    entries: list[Locked] = []
    problems: list[str] = []
    for package in cast(list[dict[str, Any]], data.get("package", [])):
        source = cast(dict[str, Any], package.get("source", {}))
        name = str(package["name"])
        kind, where = next(iter(source.items())) if source else ("none", "")
        where = str(where)
        served = kind == "registry" and where.rstrip("/") in REGISTRIES
        served = served or (kind == "url" and where.startswith(REGISTRY_FILES))
        if served:
            hashes = hashes_of(package)
            problems += [f"{lock}: {p}" for p in file_problems(package, where if kind == "url" else "")]
            if not hashes:
                problems.append(f"{lock}: {name} {package.get('version')} has no recorded hash")
            entries.append(Locked("pypi", normalized("pypi", name), str(package["version"]), hashes, str(lock)))
        elif not own_package(kind, where, normalized("pypi", name), members):
            problems.append(f"{lock}: {name} comes from {kind} = {where}, not an approved registry")
    return entries, problems


def bun_entries(lock: Path) -> tuple[list[Locked], list[str]]:
    text = re.sub(r",(\s*[}\]])", r"\1", lock.read_text(encoding="utf-8"))
    data = cast(dict[str, Any], json.loads(text))
    members = {w.strip("./") for w in cast(dict[str, Any], data.get("workspaces", {})) if w}
    entries: list[Locked] = []
    problems: list[str] = []
    for item in cast(dict[str, list[Any]], data.get("packages", {})).values():
        spec = str(item[0])
        name, _, version = spec.rpartition("@")
        if name and re.match(r"^\d", version):
            registry = str(item[1]) if len(item) > 1 and isinstance(item[1], str) else ""
            if registry and registry.rstrip("/") not in REGISTRIES:
                problems.append(f"{lock}: {spec} comes from registry {registry}, not an approved registry")
                continue
            hashes = frozenset(str(x) for x in item if isinstance(x, str) and re.match(r"^sha\d+-", x))
            if not hashes:
                problems.append(f"{lock}: {spec} has no recorded integrity hash")
            entries.append(Locked("npm", name, version, hashes, str(lock)))
            continue
        split = re.match(r"^(@?[^@]+)@(.*)$", spec)
        source = split.group(2) if split else spec
        local = re.match(r"^(?:workspace|file|link):(.*)$", source)
        if local and local.group(1).strip("./") in members:
            continue
        problems.append(f"{lock}: {spec} comes from {source}, not an approved registry")
    return entries, problems


def npm_lock_entries(lock: Path) -> tuple[list[Locked], list[str]]:
    data = cast(dict[str, Any], json.loads(lock.read_text(encoding="utf-8")))
    packages = cast(dict[str, dict[str, Any]], data.get("packages", {}))
    root = packages.get("", {})
    members = {str(w).strip("./") for w in cast(list[Any], root.get("workspaces", []))}
    members |= {
        path for path in packages if path and not path.startswith("node_modules/") and "/node_modules/" not in path
    }
    entries: list[Locked] = []
    problems: list[str] = []
    for path, item in packages.items():
        if not path or path in members:
            continue
        name = str(item.get("name") or path.rpartition("node_modules/")[2])
        resolved = str(item.get("resolved", ""))
        if item.get("link"):
            if resolved.strip("./") in members:
                continue
            problems.append(f"{lock}: {name} comes from link:{resolved}, not an approved registry")
        elif resolved.startswith(REGISTRY_FILES[1]):
            integrity = str(item.get("integrity", ""))
            if not integrity:
                problems.append(f"{lock}: {name} {item.get('version')} has no recorded integrity hash")
            entries.append(Locked("npm", name, str(item.get("version")), frozenset(integrity.split()), str(lock)))
        else:
            problems.append(f"{lock}: {name} comes from {resolved or 'nowhere recorded'}, not an approved registry")
    return entries, problems


def locks(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.name in (*LOCK_NAMES, BINARY_BUN) and not SKIPPED_DIRS.intersection(path.relative_to(root).parts):
            if "tests" in path.relative_to(root).parts and "cases" in path.relative_to(root).parts:
                continue
            found.append(path)
    return found


def entries_of(paths: Iterable[Path]) -> tuple[list[Locked], list[str]]:
    entries: list[Locked] = []
    problems: list[str] = []
    for path in paths:
        if path.name == BINARY_BUN:
            problems.append(
                f"{path}: bun.lockb can't be checked; use the text bun.lock (bun install --save-text-lockfile)"
            )
            continue
        reader = {"uv.lock": uv_entries, "bun.lock": bun_entries, "package-lock.json": npm_lock_entries}[path.name]
        found, bad = reader(path)
        entries += found
        problems += bad
    return entries, problems


def load(path: Path = APPROVED) -> dict[Key, Approval]:
    approved: dict[Key, Approval] = {}
    if not path.exists():
        return approved
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = cast(dict[str, Any], json.loads(line))
        if "meta" in record:
            continue
        item = Approval(
            str(record["ecosystem"]),
            normalized(str(record["ecosystem"]), str(record["name"])),
            str(record["version"]),
            set(cast(list[str], record["hashes"])),
        )
        approved[(item.ecosystem, item.name, item.version)] = item
    return approved


def save(approved: Mapping[Key, Approval], path: Path = APPROVED) -> None:
    lines = [
        json.dumps(
            {"meta": {"what": "approved package versions, PRODUCT.md FR-3", "writer": "mirror seed, mirror promote"}}
        )
    ]
    lines += [json.dumps(approved[k].record(), sort_keys=True) for k in sorted(approved)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check(root: Path, approved: Mapping[Key, Approval]) -> list[str]:
    entries, found = entries_of(locks(root))
    problems = [p.removeprefix(f"{root}/") for p in found]
    for entry in entries:
        item = approved.get((entry.ecosystem, entry.name, entry.version))
        relative = Path(entry.lock).relative_to(root) if Path(entry.lock).is_relative_to(root) else Path(entry.lock)
        if item is None:
            problems.append(f"{relative}: {entry.name} {entry.version} is not approved (run mirror promote)")
        elif not entry.hashes <= item.hashes:
            problems.append(f"{relative}: {entry.name} {entry.version} has files whose hashes were never approved")
    return problems


def pypi_advisories(keys: Sequence[Key]) -> dict[Key, list[str]]:
    def one(k: Key) -> tuple[Key, list[str]]:
        url = f"https://pypi.org/pypi/{k[1]}/{k[2]}/json"
        with urllib.request.urlopen(url, timeout=30) as response:
            data = cast(dict[str, Any], json.load(response))
        vulns = cast(list[dict[str, Any]], data.get("vulnerabilities", []))
        return k, sorted(str(v["id"]) for v in vulns if not v.get("withdrawn"))

    with ThreadPoolExecutor(16) as pool:
        return dict(pool.map(one, keys))


def npm_bulk(keys: Sequence[Key]) -> dict[str, list[dict[str, Any]]]:
    versions: dict[str, list[str]] = {}
    for _, name, version in keys:
        versions.setdefault(name, []).append(version)
    request = urllib.request.Request(
        "https://registry.npmjs.org/-/npm/v1/security/advisories/bulk",
        json.dumps(versions).encode(),
        {"content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return cast(dict[str, list[dict[str, Any]]], json.load(response))


def advisory_id(advisory: Mapping[str, Any]) -> str:
    found = re.search(r"GHSA(?:-[0-9a-z]{4}){3}", str(advisory.get("url", "")))
    return found.group(0) if found else str(advisory.get("github_advisory_id") or advisory.get("url") or advisory["id"])


def is_malware(advisory: Mapping[str, Any]) -> bool:
    title = str(advisory.get("title", "")).lower()
    return title.startswith(("malware in", "malicious package in")) or "CWE-506" in cast(
        list[str], advisory.get("cwe", [])
    )


def npm_matches(keys: Sequence[Key], data: Mapping[str, list[dict[str, Any]]]) -> dict[Key, list[dict[str, Any]]]:
    found: dict[Key, list[dict[str, Any]]] = {k: [] for k in keys}
    for name, items in data.items():
        for advisory in items:
            for k in keys:
                if k[1] == name and npm_in_range(k[2], str(advisory.get("vulnerable_versions", ""))):
                    found[k].append(advisory)
    return found


def npm_advisories(keys: Sequence[Key]) -> dict[Key, list[str]]:
    return {k: [advisory_id(a) for a in items] for k, items in npm_matches(keys, npm_bulk(keys)).items()}


def parts(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version.split("-")[0])[:3])


def npm_in_range(version: str, ranges: str) -> bool:
    for alternative in ranges.split("||"):
        ok = True
        for clause in re.findall(r"(<=|>=|<|>|=)?\s*v?(\d+(?:\.\d+){0,2}(?:-[\w.]+)?)", alternative):
            op, bound = clause
            have, want = parts(version), parts(bound)
            ok = ok and {
                "<": have < want,
                "<=": have <= want,
                ">": have > want,
                ">=": have >= want,
            }.get(op, have == want)
        if ok and alternative.strip():
            return True
    return False


def advisories(keys: Sequence[Key]) -> dict[Key, list[str]]:
    found = pypi_advisories([k for k in keys if k[0] == "pypi"])
    found.update(npm_advisories([k for k in keys if k[0] == "npm"]))
    return found


def seed(paths: Sequence[Path], approved: dict[Key, Approval], lookup: Advisories) -> list[str]:
    entries, problems = entries_of(paths)
    fresh = {(e.ecosystem, e.name, e.version) for e in entries} - set(approved)
    found = lookup(sorted(fresh))
    for entry in entries:
        k = (entry.ecosystem, entry.name, entry.version)
        if k in fresh and found.get(k):
            problems.append(f"refused {entry.name} {entry.version}: {', '.join(found[k])}")
            continue
        approved.setdefault(k, Approval(*k)).hashes |= entry.hashes
    return problems


def scan(approved: Mapping[Key, Approval], lookup: Advisories) -> list[str]:
    found = lookup(sorted(approved))
    problems: list[str] = []
    for k, ids in sorted(found.items()):
        if ids:
            problems.append(f"{k[1]} {k[2]} ({k[0]}): {', '.join(ids)}; upgrade to the fixed version, or pull it")
    return problems


def report(problems: list[str], ok: str) -> int:
    for problem in problems:
        sys.stdout.write(f"mirror: {problem}\n")
    sys.stdout.write(f"mirror: {'RED, ' + str(len(problems)) + ' problem(s)' if problems else ok}\n")
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mirror")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check")
    check_parser.add_argument("root", nargs="?", default=".")
    check_parser.add_argument("--approved", type=Path, default=None)
    seed_parser = commands.add_parser("seed")
    seed_parser.add_argument("locks", nargs="+", type=Path)
    seed_parser.add_argument("--approved", type=Path, default=APPROVED)
    scan_parser = commands.add_parser("scan")
    scan_parser.add_argument("--approved", type=Path, default=APPROVED)
    promote_parser = commands.add_parser("promote")
    promote_parser.add_argument("locks", nargs="+", type=Path)
    promote_parser.add_argument("--dry-run", action="store_true")
    promote_parser.add_argument("--approved", type=Path, default=None)
    promote_parser.add_argument("--root", type=Path, default=Path("."))
    pins_parser = commands.add_parser("pins")
    pins_parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args(argv)
    if args.command == "pins":
        from mirror.pins import scan as pin_scan

        root = Path(cast(str, args.root)).resolve()
        return report([str(h) for h in pin_scan(root)], "green, nothing unlocked or unpinned")
    if args.command == "check":
        root = Path(cast(str, args.root)).resolve()
        given = cast(Path | None, args.approved)
        unfixed = [] if given else run_remedy(root)
        approved = load(given) if given else with_repo(root)
        return report(unfixed + check(root, approved), f"green, {len(locks(root))} lock(s) all approved")
    if args.command == "promote" and args.approved is None:
        return run_promote_into_repo(args)
    approved = load(cast(Path, args.approved or APPROVED))
    if args.command == "scan":
        return report(scan(approved, advisories), f"green, {len(approved)} approved version(s), no new advisory")
    if args.command == "promote":
        return run_promote(args, approved)
    problems = seed(cast(list[Path], args.locks), approved, advisories)
    save(approved, cast(Path, args.approved))
    return report(problems, f"green, {len(approved)} approved version(s)")


def with_repo(root: Path) -> dict[Key, Approval]:
    approved = load(APPROVED)
    local = root / REPO_APPROVED
    if local.is_file():
        for k, item in load(local).items():
            approved.setdefault(k, Approval(*k)).hashes |= item.hashes
    return approved


def run_remedy(root: Path) -> list[str]:
    import remedy

    outcome = remedy.in_place(root)
    for line in remedy.lines(outcome):
        sys.stdout.write(f"mirror: {line}\n")
    return outcome.problems


def run_promote_into_repo(args: argparse.Namespace) -> int:
    from mirror.promote import promote, registry

    root = cast(Path, args.root).resolve()
    shipped = load(APPROVED)
    merged = {k: Approval(*k, set(v.hashes)) for k, v in with_repo(root).items()}
    problems, added, passing = promote(cast(list[Path], args.locks), merged, registry)
    shown = added if not problems else (passing if args.dry_run else [])
    for k in shown:
        sys.stdout.write(f"mirror: {'would approve' if args.dry_run else 'approved'} {k[1]} {k[2]} ({k[0]})\n")
    if added and not args.dry_run:
        local = {k: v for k, v in merged.items() if k not in shipped or not v.hashes <= shipped[k].hashes}
        save(local, root / REPO_APPROVED)
    return report(problems, f"green, {len(added)} version(s) {'would be ' if args.dry_run else ''}approved")


def run_promote(args: argparse.Namespace, approved: dict[Key, Approval]) -> int:
    from mirror.promote import promote, registry

    problems, added, passing = promote(cast(list[Path], args.locks), approved, registry)
    shown = added if not problems else (passing if args.dry_run else [])
    for k in shown:
        sys.stdout.write(f"mirror: {'would approve' if args.dry_run else 'approved'} {k[1]} {k[2]} ({k[0]})\n")
    if added and not args.dry_run:
        save(approved, cast(Path, args.approved))
    return report(problems, f"green, {len(added)} version(s) {'would be ' if args.dry_run else ''}approved")


if __name__ == "__main__":
    raise SystemExit(main())
