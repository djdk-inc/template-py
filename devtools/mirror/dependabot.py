"""Dependabot proposes each update only after a 7-day cooldown (security-infrastructure FR16).

Every ecosystem a repo uses needs an entry in `.github/dependabot.yml` for the folder that holds it, with
`cooldown: default-days:` of at least 7, the same hold `mirror promote` keeps. A `semver-major-days`,
`semver-minor-days` or `semver-patch-days` under 7, a non-empty `cooldown.exclude`, an `ignore` of
`dependency-name: "*"` and `open-pull-requests-limit: 0` are hits too: each skips the hold or switches updates off. Ecosystems come from tracked files: a
`uv.lock` (uv), a `bun.lock` (bun or npm), a `package-lock.json` (npm), a workflow under `.github/workflows/`
(github-actions) and a Dockerfile or Containerfile in any letter case (docker).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, cast

import yaml

COOLDOWN_DAYS = 7
CONFIGS = (".github/dependabot.yml", ".github/dependabot.yaml")
DOCKERFILE = re.compile(r"^(dockerfile|containerfile)(\..+)?$|\.(dockerfile|containerfile)$", re.IGNORECASE)
SEMVER_DAYS = ("semver-major-days", "semver-minor-days", "semver-patch-days")


@dataclass(frozen=True)
class Need:
    ecosystems: frozenset[str]
    folder: str
    because: str


def folder_of(path: str) -> str:
    parent = str(PurePosixPath(path).parent)
    return "/" if parent == "." else "/" + parent


def needs(tracked: list[str]) -> Iterator[Need]:
    for path in tracked:
        name = PurePosixPath(path).name
        if name == "uv.lock":
            yield Need(frozenset({"uv"}), folder_of(path), path)
        elif name in {"bun.lock", "bun.lockb"}:
            yield Need(frozenset({"bun", "npm"}), folder_of(path), path)
        elif name == "package-lock.json":
            yield Need(frozenset({"npm"}), folder_of(path), path)
        elif DOCKERFILE.search(name):
            yield Need(frozenset({"docker"}), folder_of(path), path)
    if any(p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml")) for p in tracked):
        yield Need(frozenset({"github-actions"}), "/", ".github/workflows/")


def normal(folder: str) -> str:
    stripped = folder.strip().rstrip("/")
    return "/" + stripped.lstrip("./").lstrip("/") if stripped not in {"", "/", "."} else "/"


def covers(entry: dict[str, Any], need: Need) -> bool:
    if entry.get("package-ecosystem") not in need.ecosystems:
        return False
    listed = [entry["directory"]] if "directory" in entry else list(entry.get("directories") or [])
    folders = {normal(str(f)) for f in listed}
    return need.folder in folders or "/**" in folders or "/*" in folders and need.folder.count("/") == 1


def line_of(text: str, ecosystem: str, index: int) -> int:
    found = [
        n
        for n, line in enumerate(text.splitlines(), 1)
        if re.search(r"package-ecosystem:\s*['\"]?" + re.escape(ecosystem), line)
    ]
    return found[min(index, len(found) - 1)] if found else 1


def cooldown_days(entry: dict[str, Any]) -> int:
    cooldown = entry.get("cooldown")
    if not isinstance(cooldown, dict):
        return 0
    days = cast(dict[str, Any], cooldown).get("default-days", 0)
    return days if isinstance(days, int) else 0


def weakened(entry: dict[str, Any]) -> list[str]:
    ecosystem = entry.get("package-ecosystem", "")
    cooldown = cast(dict[str, Any], entry.get("cooldown") if isinstance(entry.get("cooldown"), dict) else {})
    found: list[str] = []
    for key in SEMVER_DAYS:
        days = cooldown.get(key)
        if key in cooldown and not (isinstance(days, int) and days >= COOLDOWN_DAYS):
            found.append(f"Dependabot {ecosystem} {key} is {days}, under the {COOLDOWN_DAYS}-day cooldown")
    if cooldown.get("exclude"):
        found.append(f"Dependabot {ecosystem} cooldown exclude lets those dependencies skip the cooldown; remove it")
    ignored = cast(list[Any], entry.get("ignore") or [])
    if any(isinstance(i, dict) and str(cast(dict[str, Any], i).get("dependency-name")) == "*" for i in ignored):
        found.append(f'Dependabot {ecosystem} ignore names dependency-name "*", which switches updates off')
    if entry.get("open-pull-requests-limit") == 0:
        found.append(f"Dependabot {ecosystem} open-pull-requests-limit: 0 switches updates off")
    return found


def problems(tracked: list[str], text_of: dict[str, str]) -> list[tuple[str, int, str]]:
    wanted = list(needs(tracked))
    config = next((c for c in CONFIGS if c in text_of), None)
    if config is None:
        return [
            (CONFIGS[0], 1, f"no Dependabot config, but {need.because} needs one with a {COOLDOWN_DAYS}-day cooldown")
            for need in wanted
        ][:1]
    text = text_of[config]
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        return [(config, 1, "Dependabot config is not valid YAML")]
    updates = cast(list[Any], cast(dict[str, Any], loaded or {}).get("updates") or [])
    entries = [cast(dict[str, Any], e) for e in updates if isinstance(e, dict)]
    found: list[tuple[str, int, str]] = []
    seen: dict[str, int] = {}
    for entry in entries:
        ecosystem = str(entry.get("package-ecosystem", ""))
        index = seen.get(ecosystem, 0)
        seen[ecosystem] = index + 1
        if cooldown_days(entry) < COOLDOWN_DAYS:
            found.append(
                (
                    config,
                    line_of(text, ecosystem, index),
                    (
                        f"Dependabot {ecosystem} updates have no {COOLDOWN_DAYS}-day cooldown; "
                        f"add cooldown: default-days: {COOLDOWN_DAYS}"
                    ),
                )
            )
        found += [(config, line_of(text, ecosystem, index), why) for why in weakened(entry)]
    for need in wanted:
        if not any(covers(entry, need) for entry in entries):
            kinds = " or ".join(sorted(need.ecosystems))
            found.append((config, 1, f"Dependabot has no {kinds} entry for {need.folder}, which {need.because} needs"))
    return found
