"""Mine Claude Code transcripts for interrupts and settle them up front (directive 26).

autonomy extract            new transcript lines -> <data>/events.jsonl (--full rescans everything)
autonomy digest --since D   the interrupts since date D as markdown -> <data>/digests/<today>.md, with
                            policy ladder proposals for each repo's policy.toml (directive 28; never edits)
autonomy hook stop|ask      Claude Code hooks: hold go/no-go and settled questions
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from autonomy import digest, hooks, store
from autonomy.transcript import load_signals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autonomy", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--data", type=Path, default=None, help="data home (default $AUTONOMY_DATA or ~/workspace/autonomy-data)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("extract")
    ex.add_argument("--root", type=Path, default=store.DEFAULT_ROOT)
    ex.add_argument("--full", action="store_true")

    dg = sub.add_parser("digest")
    dg.add_argument("--since", default=None, help="ISO date; default: 7 days ago")
    dg.add_argument("--stdout", action="store_true")
    dg.add_argument(
        "--policy",
        type=Path,
        action="append",
        default=None,
        help="a repo's policy.toml to propose ladder moves for (repeatable; default: ~/workspace/*/policy.toml)",
    )

    hk = sub.add_parser("hook")
    hk.add_argument("event", choices=["stop", "ask"])

    args = parser.parse_args(argv)
    data: Path = args.data or store.data_home()

    if args.command == "hook":
        return hooks.run(args.event, sys.stdin.read(), sys.stdout)

    if args.command == "extract":
        scanned, added = store.extract(args.root, data, load_signals(), full=args.full)
        print(f"scanned {scanned} transcripts, added {added} events -> {store.events_path(data)}")
        return 0

    today = dt.date.today()
    start = args.since or (today - dt.timedelta(days=7)).isoformat()
    registries = args.policy if args.policy is not None else sorted(store.WORKSPACE.glob("*/policy.toml"))
    text = digest.render(store.load_events(data), start, registries)
    if args.stdout:
        print(text)
        return 0
    out = data / "digests" / f"{today.isoformat()}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(out)
    return 0
