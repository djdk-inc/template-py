"""frlint's live eval (PRODUCT.md FR-12): the linter on the real PRODUCT.md of each sibling checkout, read-only.

    python -m frlint.live [WORKSPACE] [--repos a,b,c]

For each repo it prints the FRs found, the FR headings a plain count finds, and the gaps by kind. Green when at
least three repos were read and the linter saw every FR heading in each. It writes nothing.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from frlint import Place, lint, parse, repo_name

PLAIN_FR = re.compile(r"^#{2,4}\s+FR-?\d+\b", re.MULTILINE)
FENCED = re.compile(r"^\s*(```|~~~).*?^\s*(```|~~~)", re.MULTILINE | re.DOTALL)
MIN_REPOS = 3


def survey(root: Path, workspace: Path) -> tuple[int, int, Counter[str]]:
    text = (root / "PRODUCT.md").read_text(encoding="utf-8")
    doc = parse(text)
    gaps, _ = lint(doc, Place(root, repo_name(root), workspace))
    kinds = Counter(gap.key.split(" ", 1)[1] for gap in gaps)
    return len(doc.frs), len(PLAIN_FR.findall(FENCED.sub("", text))), kinds


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frlint.live")
    parser.add_argument("workspace", nargs="?", type=Path, default=Path.cwd().parent)
    parser.add_argument("--repos", default="")
    args = parser.parse_args(argv)
    workspace = cast(Path, args.workspace).resolve()
    wanted = [name for name in cast(str, args.repos).split(",") if name]
    roots = [workspace / name for name in wanted] or sorted(p.parent for p in workspace.glob("*/PRODUCT.md"))
    read = 0
    missed = 0
    for root in roots:
        if not (root / "PRODUCT.md").is_file():
            sys.stdout.write(f"{root.name}: no PRODUCT.md\n")
            continue
        frs, headings, kinds = survey(root, workspace)
        read += 1
        missed += frs != headings
        detail = ", ".join(f"{count} {kind}" for kind, count in kinds.most_common())
        sys.stdout.write(f"{root.name}: {frs} FRs ({headings} headings), {sum(kinds.values())} gaps: {detail}\n")
    green = read >= MIN_REPOS and missed == 0
    sys.stdout.write(f"frlint.live: {'PASS' if green else 'FAIL'} {read} repo(s) read, {missed} with FRs unseen\n")
    return 0 if green else 1


if __name__ == "__main__":
    raise SystemExit(main())
