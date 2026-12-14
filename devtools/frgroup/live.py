"""frgroup's live eval (directive 44): the check on every real branch main lacks, in each sibling checkout, read-only.

    python -m frgroup.live [WORKSPACE] [--repos a,b,c]

For each repo with a PRODUCT.md it runs frgroup on every origin branch not yet on origin/main and prints one line
per branch: the groups it builds, or why it passed (groceries' work/fr-016-missed is the stack of FR groups that
stalled it on 2026-12-13). Green when at least three repos were read and every branch sharing history with main
could be checked. It fetches nothing and writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from frgroup import Refused, check, git

MIN_REPOS = 3


def branches(root: Path) -> list[str]:
    listed = git(root, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin", check=False).split()
    names = [name.removeprefix("origin/") for name in listed if name not in {"origin", "origin/HEAD", "origin/main"}]
    return [
        name
        for name in names
        if git(root, "rev-list", "--count", f"origin/main..origin/{name}", check=False).strip() not in {"", "0"}
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frgroup.live")
    parser.add_argument("workspace", nargs="?", type=Path, default=Path.cwd().parent)
    parser.add_argument("--repos", default="")
    args = parser.parse_args(argv)
    workspace = cast(Path, args.workspace).resolve()
    wanted = [name for name in cast(str, args.repos).split(",") if name]
    roots = [workspace / name for name in wanted] or sorted(p.parent for p in workspace.glob("*/PRODUCT.md"))
    read = errors = mixed = 0
    for root in roots:
        if not (root / "PRODUCT.md").is_file() or not (root / ".git").exists():
            continue
        read += 1
        names = branches(root)
        sys.stdout.write(f"{root.name}: {len(names)} branch(es) ahead of main\n")
        for name in names:
            try:
                verdict = check(root, f"origin/{name}", name, "refs/remotes/origin/main")
            except Refused as error:
                errors += "shares no history" not in str(error)
                sys.stdout.write(f"  {name}: ERROR {error}\n")
                continue
            mixed += not verdict.ok
            sys.stdout.write(f"  {name}: {'RED' if not verdict.ok else 'green'}: {verdict.lines[0]}\n")
    sys.stdout.write(f"frgroup.live: {read} repo(s) read, {mixed} branch(es) building more than one group\n")
    green = read >= MIN_REPOS and errors == 0
    sys.stdout.write(f"frgroup.live: {'PASS' if green else 'FAIL'} ({errors} branch(es) unchecked)\n")
    return 0 if green else 1


if __name__ == "__main__":
    raise SystemExit(main())
