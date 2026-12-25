"""remedy: an advisory is fixed by the tooling, never accepted (PRODUCT.md FR-32).

    remedy [ROOT]

Every package in every uv.lock, bun.lock and package-lock.json under ROOT is looked up. A flagged one is moved to
the newest stable version with no advisory or malware report, inside its major when one exists there, overriding a
parent's pin when the pin holds it back. Where no such version exists, the direct dependencies that bring it in are
removed and `security-escalations.toml` records it for the owner. The run stays red while the gate or the code
still names something that was removed, until a replacement exists. There is no option to skip or accept one.

`land` runs this on the tree it is about to gate and `mirror check` runs it in every gate, so nobody calls it by hand.
"""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import mirror
from mirror import Key, key, normalized
from mirror.promote import fetch, promote, registry
from toolversion import banner

ESCALATIONS = "security-escalations.toml"
MANIFESTS = {"uv.lock": "pyproject.toml", "bun.lock": "package.json", "package-lock.json": "package.json"}
STABLE = {"pypi": re.compile(r"^\d+(\.\d+)*(\.post\d+)?$"), "npm": re.compile(r"^\d+\.\d+\.\d+$")}
GATE_FILES = re.compile(r"^(baseline[\w.]*\.toml|lefthook[\w-]*\.toml|preflight\.toml|justfile|scripts/.+)$")
ROUNDS = 5


class Broken(Exception):
    """Nothing can be decided (the lock does not resolve, a registry is unreachable): fail, change nothing more."""


@dataclass(frozen=True)
class Sources:
    advisories: Callable[[Sequence[Key]], dict[Key, list[str]]]
    fixed: Callable[[str, str, Sequence[str]], list[str]]
    approve: Callable[[Path, Sequence[Path]], list[str]]


@dataclass
class Outcome:
    fixed: list[str] = field(default_factory=lambda: list[str]())
    removed: list[str] = field(default_factory=lambda: list[str]())
    problems: list[str] = field(default_factory=lambda: list[str]())
    notes: list[str] = field(default_factory=lambda: list[str]())


def order(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def published(ecosystem: str, name: str) -> list[str]:
    if ecosystem == "pypi":
        data = fetch(f"https://pypi.org/pypi/{name}/json") or {}
        return list(cast(dict[str, Any], data.get("releases", {})))
    data = fetch(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}") or {}
    return list(cast(dict[str, Any], data.get("versions", {})))


def fixed_versions(ecosystem: str, name: str, current: Sequence[str]) -> list[str]:
    """Up to three clean stable versions above the flagged ones, the current major's first, newest first."""
    floor = max(order(v) for v in current)
    newer = sorted(
        (v for v in published(ecosystem, name) if STABLE[ecosystem].match(v) and order(v) > floor),
        key=order,
        reverse=True,
    )
    newer.sort(key=lambda v: order(v)[0] != floor[0])
    clean: list[str] = []
    for version in newer:
        release = registry((ecosystem, name, version))
        if release.served and not (release.yanked or release.advisories or release.malware):
            clean.append(version)
            if len(clean) == 3:
                break
    return clean


def approve(root: Path, paths: Sequence[Path]) -> list[str]:
    shipped = mirror.load(mirror.APPROVED)
    merged = {k: mirror.Approval(*k, set(v.hashes)) for k, v in mirror.with_repo(root).items()}
    problems, added, _ = promote(paths, merged, registry)
    local = root / mirror.REPO_APPROVED
    before = mirror.load(local)
    after = {k: v for k, v in merged.items() if k not in shipped or not v.hashes <= shipped[k].hashes}
    flagged = mirror.advisories(sorted(after))
    after = {k: v for k, v in after.items() if not flagged.get(k)}
    if added and after != before or local.exists() and set(after) != set(before):
        mirror.save(after, local)
    return problems


LIVE = Sources(mirror.advisories, fixed_versions, approve)


def run(cwd: Path, *cmd: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise Broken(f"{cmd[0]} is not installed") from error


def locked(lock: Path) -> list[Key]:
    """The registry packages a lock holds. The project's own members and source installs are not registry packages."""
    if lock.name == "uv.lock":
        packages = cast(list[dict[str, Any]], tomllib.loads(lock.read_text()).get("package", []))
        return sorted(
            {
                key("pypi", str(p["name"]), str(p["version"]))
                for p in packages
                if "version" in p and ({"registry", "url"} & set(cast(dict[str, str], p.get("source", {}))))
            }
        )
    entries, _ = mirror.entries_of([lock])
    return sorted({(e.ecosystem, e.name, e.version) for e in entries})


def flagged_in(lock: Path, sources: Sources) -> dict[str, tuple[str, list[str], list[str]]]:
    found: dict[str, tuple[str, list[str], list[str]]] = {}
    for k, ids in sorted(sources.advisories(locked(lock)).items()):
        if ids:
            _, versions, seen = found.setdefault(k[1], (k[0], [], []))
            versions.append(k[2])
            seen.extend(i for i in ids if i not in seen)
    return found


def bound(target: str) -> str:
    return f">={target},<{order(target)[0] + 1}"


def requirement_name(requirement: str) -> str:
    return normalized("pypi", re.split(r"[\s\[<>=!~;@]", requirement.strip(), maxsplit=1)[0])


def set_overrides(pyproject: Path, name: str, requirement: str | None) -> None:
    """Replace (or drop) one package's entry in `[tool.uv] override-dependencies`, leaving the rest of the file."""
    text = pyproject.read_text(encoding="utf-8")
    uv = cast(dict[str, Any], tomllib.loads(text).get("tool", {})).get("uv", {})
    current = cast(list[str], cast(dict[str, Any], uv).get("override-dependencies", []))
    kept = [r for r in current if requirement_name(r) != name]
    wanted = [*kept, *([requirement] if requirement else [])]
    if wanted == current:
        return
    line = f"override-dependencies = [{', '.join(json.dumps(r) for r in wanted)}]\n"
    array = re.compile(r"^override-dependencies\s*=\s*\[(?:\"[^\"]*\"|'[^']*'|[^\]\"'])*\][^\n]*\n", re.MULTILINE)
    if array.search(text):
        text = array.sub(lambda _: line if wanted else "", text, count=1)
    elif re.search(r"^\[tool\.uv\]\s*$", text, re.MULTILINE):
        text = re.sub(r"^\[tool\.uv\][ \t]*\n", lambda m: m.group(0) + line, text, count=1, flags=re.MULTILINE)
    else:
        text = f"{text.rstrip()}\n\n[tool.uv]\n{line}"
    pyproject.write_text(text, encoding="utf-8")


def uv_upgrade(lock: Path, name: str, candidates: Sequence[str], bad: Sequence[str]) -> str | None:
    pyproject = lock.parent / "pyproject.toml"
    for target in candidates:
        saved = pyproject.read_text(encoding="utf-8"), lock.read_text(encoding="utf-8")
        pin = re.compile(rf"([\"']{re.escape(name)}(?:\[[^\]]*\])?\s*==\s*)[\w.]+", re.IGNORECASE)
        pyproject.write_text(pin.sub(lambda m, t=target: m.group(1) + t, saved[0]), encoding="utf-8")
        for override in (False, True):
            if override:
                set_overrides(pyproject, name, f"{name}{bound(target)}")
            done = run(lock.parent, "uv", "lock", "--upgrade-package", name)
            versions = [k[2] for k in locked(lock) if k[1] == name]
            if done.returncode == 0 and not set(versions) & set(bad):
                return ", ".join(versions) or target
        pyproject.write_text(saved[0], encoding="utf-8")
        lock.write_text(saved[1], encoding="utf-8")
    return None


def graph_of(lock: Path) -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {}
    if lock.name == "uv.lock":
        for package in cast(list[dict[str, Any]], tomllib.loads(lock.read_text()).get("package", [])):
            groups = [
                package.get("dependencies", []),
                *package.get("optional-dependencies", {}).values(),
            ]
            names = {normalized("pypi", str(d["name"])) for group in groups for d in cast(list[dict[str, Any]], group)}
            edges.setdefault(normalized("pypi", str(package["name"])), set()).update(names)
        return edges
    data = cast(dict[str, Any], json.loads(re.sub(r",(\s*[}\]])", r"\1", lock.read_text(encoding="utf-8"))))
    for path, item in cast(dict[str, Any], data.get("packages", {})).items():
        if lock.name == "bun.lock":
            parts = cast(list[Any], item)
            name = str(parts[0]).rpartition("@")[0]
            found: list[dict[str, Any]] = [x for x in parts[1:] if isinstance(x, dict)]
            fields = found[0] if found else dict[str, Any]()
        else:
            name, fields = path.rpartition("node_modules/")[2], cast(dict[str, Any], item)
        for kind in ("dependencies", "optionalDependencies"):
            edges.setdefault(name, set()).update(cast(dict[str, str], fields.get(kind, {})))
    return edges


def direct_of(lock: Path) -> list[tuple[str, tuple[str, ...]]]:
    """Each direct dependency with the flags that remove it."""
    if lock.name != "uv.lock":
        data = cast(dict[str, Any], json.loads((lock.parent / "package.json").read_text(encoding="utf-8")))
        kinds = ("dependencies", "devDependencies", "optionalDependencies")
        return [(str(name), ()) for kind in kinds for name in cast(dict[str, str], data.get(kind, {}))]
    data = tomllib.loads((lock.parent / "pyproject.toml").read_text(encoding="utf-8"))
    project = cast(dict[str, Any], data.get("project", {}))
    found = [(requirement_name(r), ()) for r in cast(list[str], project.get("dependencies", []))]
    for extra, items in cast(dict[str, list[str]], project.get("optional-dependencies", {})).items():
        found += [(requirement_name(r), ("--optional", extra)) for r in items]
    for group, items in cast(dict[str, list[Any]], data.get("dependency-groups", {})).items():
        found += [(requirement_name(r), ("--group", group)) for r in items if isinstance(r, str)]
    return cast(list[tuple[str, tuple[str, ...]]], found)


def reaches(graph: Mapping[str, set[str]], start: str, goal: str) -> bool:
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name == goal:
            return True
        if name not in seen:
            seen.add(name)
            todo.extend(graph.get(name, set()))
    return False


def provides(folder: Path, name: str) -> tuple[list[str], list[str]]:
    """The import names and commands an installed distribution brings, so their users can be found once it is gone."""
    modules, commands = {name.replace("-", "_")}, {name}
    for info in folder.glob(".venv/lib/python*/site-packages/*.dist-info"):
        if normalized("pypi", info.name.removesuffix(".dist-info").rpartition("-")[0]) != name:
            continue
        record = info / "RECORD"
        for line in record.read_text(encoding="utf-8").splitlines() if record.is_file() else []:
            path = line.split(",")[0]
            top, _, rest = path.partition("/")
            if "/bin/" in path and path.startswith(".."):
                commands.add(path.rpartition("/")[2])
            elif rest and top.isidentifier() and rest.endswith(".py"):
                modules.add(top)
            elif not rest and top.endswith(".py"):
                modules.add(top.removesuffix(".py"))
        points = info / "entry_points.txt"
        if points.is_file():
            section = re.search(r"\[console_scripts\]\n((?:[^\[\n].*\n?)*)", points.read_text(encoding="utf-8"))
            commands.update(line.split("=")[0].strip() for line in (section.group(1) if section else "").splitlines())
    return sorted(modules), sorted(c for c in commands if c)


def remove(root: Path, lock: Path, name: str, versions: list[str], ids: list[str], outcome: Outcome) -> None:
    graph = graph_of(lock)
    found = [(direct, flags) for direct, flags in direct_of(lock) if reaches(graph, direct, name)]
    if not found:
        outcome.problems.append(f"{name} {', '.join(versions)} has no fix and no direct dependency to remove")
        return
    if lock.name == "uv.lock":
        run(lock.parent, "uv", "sync", "--locked", "--all-groups", "--all-extras")
    modules: set[str] = set()
    commands: set[str] = set()
    for direct, _ in found:
        more = provides(lock.parent, direct)
        modules.update(more[0])
        commands.update(more[1])
    for direct, flags in found:
        if lock.name == "uv.lock":
            done = run(lock.parent, "uv", "remove", "--no-sync", *flags, direct)
            set_overrides(lock.parent / "pyproject.toml", direct, None)
        elif lock.name == "bun.lock":
            done = run(lock.parent, "bun", "remove", direct)
        else:
            done = run(lock.parent, "npm", "uninstall", "--package-lock-only", "--ignore-scripts", direct)
        if done.returncode != 0:
            raise Broken(f"could not remove {direct}: {done.stderr.strip()}")
    gone = sorted({direct for direct, _ in found})
    record = {
        "date": datetime.datetime.now(datetime.UTC).date().isoformat(),
        "package": name,
        "versions": versions,
        "advisories": ids,
        "lock": lock.relative_to(root).as_posix(),
        "removed": gone,
        "modules": sorted(modules),
        "commands": sorted(commands),
    }
    body = "".join(f"{k} = {json.dumps(v)}\n" for k, v in record.items())
    with (root / ESCALATIONS).open("a", encoding="utf-8") as handle:
        handle.write(f"[[escalation]]\n{body}\n")
    outcome.removed.append(f"{', '.join(gone)}: {name} has no fixed version ({', '.join(ids)}); see {ESCALATIONS}")


def override_npm(lock: Path, name: str, candidates: Sequence[str], bad: Sequence[str]) -> str | None:
    manifest = lock.parent / "package.json"
    install = (
        ("bun", "install", "--ignore-scripts")
        if lock.name == "bun.lock"
        else ("npm", "install", "--package-lock-only", "--ignore-scripts")
    )
    for target in candidates:
        saved = manifest.read_text(encoding="utf-8"), lock.read_text(encoding="utf-8")
        data = cast(dict[str, Any], json.loads(saved[0]))
        direct = False
        for kind in ("dependencies", "devDependencies", "optionalDependencies"):
            if name in data.get(kind, {}):
                data[kind][name], direct = target, True
        if not direct:
            data.setdefault("overrides", {})[name] = target
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        done = run(lock.parent, *install)
        versions = [k[2] for k in locked(lock) if k[1] == name]
        if done.returncode == 0 and not set(versions) & set(bad):
            return ", ".join(versions) or target
        manifest.write_text(saved[0], encoding="utf-8")
        lock.write_text(saved[1], encoding="utf-8")
    return None


def locks(root: Path) -> list[Path]:
    return [p for p in mirror.locks(root) if p.name in MANIFESTS and (p.parent / MANIFESTS[p.name]).is_file()]


def mend(root: Path, lock: Path, sources: Sources, outcome: Outcome) -> bool:
    stuck: set[str] = set()
    changed = False
    for _ in range(ROUNDS):
        flagged = {n: v for n, v in flagged_in(lock, sources).items() if n not in stuck}
        if not flagged:
            return changed
        if not changed and lock.name == "uv.lock" and run(lock.parent, "uv", "lock", "--check").returncode:
            raise Broken(f"{lock}: does not match its pyproject.toml or cannot be resolved; `uv lock` it first")
        changed = True
        for name, (ecosystem, versions, ids) in flagged.items():
            if name not in {k[1] for k in locked(lock)}:
                continue
            candidates = sources.fixed(ecosystem, name, versions)
            if not candidates:
                remove(root, lock, name, versions, ids, outcome)
                stuck.add(name)
                continue
            upgrade = uv_upgrade if lock.name == "uv.lock" else override_npm
            got = upgrade(lock, name, candidates, versions)
            if got is None:
                stuck.add(name)
                outcome.problems.append(f"{name} {', '.join(versions)}: {candidates[0]} is fixed but does not resolve")
            else:
                outcome.fixed.append(f"{name} {', '.join(versions)} -> {got} ({', '.join(ids)})")
    for name, (_, versions, ids) in flagged_in(lock, sources).items():
        outcome.problems.append(f"{name} {', '.join(versions)} is still flagged ({', '.join(ids)})")
    return changed


def tracked(root: Path) -> list[str]:
    listed = run(root, "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if listed.returncode == 0:
        return [p for p in listed.stdout.split("\0") if p]
    return [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".venv" not in p.parts]


def missing(root: Path) -> list[str]:
    """What an escalation removed that the gate or the code still names: red until a replacement exists."""
    record = root / ESCALATIONS
    if not record.is_file():
        return []
    problems: list[str] = []
    files = tracked(root)
    for item in cast(list[dict[str, Any]], tomllib.loads(record.read_text()).get("escalation", [])):
        lock = root / str(item["lock"])
        folder = lock.parent.relative_to(root).as_posix()
        prefix = "" if folder == "." else f"{folder}/"
        present = {direct for direct, _ in direct_of(lock)} if lock.is_file() else set[str]()
        if set(cast(list[str], item["removed"])) <= present:
            continue
        modules = "|".join(map(re.escape, cast(list[str], item["modules"])))
        commands = "|".join(map(re.escape, cast(list[str], item["commands"])))
        imports = re.compile(
            rf"^\s*(?:import|from)\s+(?:{modules})\b|[\"']-m[\"'],\s*[\"'](?:{modules})[\"']", re.MULTILINE
        )
        called = re.compile(rf"(?<![\w.-])(?:{commands})(?![\w-])")
        for name in files:
            if not name.startswith(prefix) or not (root / name).is_file():
                continue
            local = name.removeprefix(prefix)
            code, gate = local.endswith(".py"), bool(GATE_FILES.match(local))
            if not (code or gate):
                continue
            text = (root / name).read_text(encoding="utf-8", errors="replace")
            if (code and imports.search(text)) or (gate and called.search(text)):
                problems.append(f"{name} still uses {', '.join(item['removed'])}, removed for {item['package']}")
    return problems


@contextmanager
def one_at_a_time(root: Path) -> Generator[None]:
    name = hashlib.sha256(str(root).encode()).hexdigest()[:16]
    with (Path(tempfile.gettempdir()) / f"remedy-{name}.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def fix(root: Path, sources: Sources = LIVE) -> Outcome:
    outcome = Outcome()
    with one_at_a_time(root):
        try:
            changed = [lock for lock in locks(root) if mend(root, lock, sources, outcome)]
            if changed:
                outcome.notes += sources.approve(root, changed)
            outcome.problems += missing(root)
        except (Broken, OSError) as error:
            outcome.problems.append(str(error))
    return outcome


def written(root: Path) -> list[str]:
    names = {*MANIFESTS, *MANIFESTS.values(), mirror.REPO_APPROVED, ESCALATIONS}
    status = run(root, "git", "status", "--porcelain", "--untracked-files=all", "-z")
    return [e[3:] for e in status.stdout.split("\0") if e and Path(e[3:]).name in names]


def commit(root: Path) -> str | None:
    files = written(root)
    if not files:
        return None
    for args in (("git", "add", "--", *files), ("git", "commit", "--no-verify", "-qm", MESSAGE, "--", *files)):
        if (done := run(root, *args)).returncode != 0:
            raise Broken(f"the fix is in the tree but was not committed: {done.stderr.strip()}")
    return run(root, "git", "rev-parse", "HEAD").stdout.strip()


MESSAGE = "remedy: move off flagged package versions"


def own_branch(root: Path) -> bool:
    """Commit only on a named branch that is not the trunk: never on land's detached tree or on main."""
    branch = run(root, "git", "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    trunk = run(root, "git", "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    return bool(branch) and branch != (trunk.removeprefix("origin/") or "main")


def in_place(root: Path, sources: Sources = LIVE) -> Outcome:
    """Fix the checkout a gate is running in, and commit the fix unless it would sweep up someone's own edits."""
    clean = own_branch(root) and not written(root)
    outcome = fix(root, sources)
    if clean and (outcome.fixed or outcome.removed):
        try:
            commit(root)
        except Broken as error:
            outcome.problems.append(str(error))
    return outcome


def lines(outcome: Outcome) -> list[str]:
    return [
        *(f"fixed {line}" for line in outcome.fixed),
        *(f"removed {line}" for line in outcome.removed),
        *(f"note: {line}" for line in outcome.notes),
        *(f"RED {line}" for line in outcome.problems),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--version"]:
        sys.stdout.write(f"{banner('remedy')}\n")
        return 0
    if len(args) > 1 or any(a.startswith("-") for a in args):
        sys.stdout.write("usage: remedy [ROOT]\n")
        return 2
    root = Path(args[0] if args else ".").resolve()
    outcome = in_place(root)
    for line in lines(outcome) or ["green, nothing flagged"]:
        sys.stdout.write(f"remedy: {line}\n")
    return 1 if outcome.problems else 0
