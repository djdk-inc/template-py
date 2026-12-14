"""The fan-out manifest's live eval (directive 41): every real manifest against its repo, read-only.

    python -m fanout.live [--dir DIR] [WORKSPACE]

For each `<repo>.json` in DIR (default FANOUT_MANIFESTS, /mnt/project-files/fanout) it validates the manifest, then
reads the repo's checkout `WORKSPACE/<name>` (default the parent of the working directory) and checks it against
reality: every FR whose Status on origin/main is not done sits in exactly one group, and every started group's branch
exists on origin. One line per manifest; green when at least one manifest was read and every one held. It fetches
nothing and writes nothing.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from fanout import manifest

HEADING = re.compile(r"^### (?:FR|P)-?0*([1-9][0-9]*)\b")
STATUS = re.compile(r"^- \*\*Status:\*\* *(\S+)")


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def open_frs(product: str) -> set[str]:
    found: set[str] = set()
    current: str | None = None
    for line in product.splitlines():
        heading = HEADING.match(line)
        if heading:
            current = f"FR{heading.group(1)}"
            continue
        status = STATUS.match(line)
        if current and status:
            if status.group(1).strip(".,;()") != "done":
                found.add(current)
            current = None
    return found


def against_repo(doc: dict[str, Any], root: Path) -> list[str]:
    product = git(root, "show", "origin/main:PRODUCT.md")
    if product.returncode != 0:
        return [f"no origin/main:PRODUCT.md in {root}"]
    groups = cast(list[dict[str, Any]], doc["groups"])
    listed: dict[str, list[str]] = {}
    for group in groups:
        for fr in cast(list[str], group["frs"]):
            listed.setdefault(fr.replace("-", ""), []).append(cast(str, group["id"]))
    problems = [f"{fr} is open on main but in no group" for fr in sorted(open_frs(product.stdout) - set(listed))]
    for group in groups:
        if group["state"] in ("started", "lead"):
            ref = f"refs/remotes/origin/{group['branch']}"
            if git(root, "rev-parse", "--verify", "--quiet", ref).returncode != 0:
                problems.append(f"{group['id']}: branch {group['branch']} is not on origin")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fanout.live")
    parser.add_argument("workspace", nargs="?", type=Path, default=Path.cwd().parent)
    parser.add_argument("--dir", type=Path, default=None)
    args = parser.parse_args(argv)
    folder = cast(Path | None, args.dir) or manifest.manifest_dir()
    workspace = cast(Path, args.workspace).resolve()
    paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
    bad = 0
    for path in paths:
        doc, problems = manifest.load(path)
        if doc is None:
            bad += 1
            sys.stdout.write(f"{path.name}: RED: {'; '.join(problems)}\n")
            continue
        root = workspace / cast(str, doc["repo"]).split("/", 1)[1]
        problems = against_repo(doc, root)
        bad += bool(problems)
        groups = cast(list[dict[str, Any]], doc["groups"])
        verdict = "RED: " + "; ".join(problems) if problems else f"green: {len(groups)} group(s) cover the open FRs"
        sys.stdout.write(f"{path.name}: {verdict}\n")
    green = bool(paths) and bad == 0
    sys.stdout.write(f"fanout.live: {'PASS' if green else 'FAIL'} ({len(paths)} manifest(s), {bad} red)\n")
    return 0 if green else 1


if __name__ == "__main__":
    sys.exit(main())
