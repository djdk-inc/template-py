"""fanout: start every ready FR in parallel, one branch, worktree and session each (directive 29).

fanout                  fetch, print the plan, start each ready FR (branch, worktree, frozen goal, session)
fanout --dry-run        fetch and print the plan; start nothing
fanout hook stop|guard  Claude Code hooks: the frontend's Stop hook and the edit guard (fanout/hooks.py)
fanout hook land        what `land` runs after each landing; reports, never fails the landing
fanout manifest validate PATH...         check fan-out manifests; one line per problem (fanout/manifest.py)
fanout manifest pending [--dir DIR]      the groups to start now, one JSON line each, across every manifest in DIR
fanout manifest mark PATH GROUP --state S [--session ID]   update one group in place, locked and re-validated
fanout manifest new OWNER/REPO --lead NAME                 print a skeleton to fill in

The manifest is how a project lead hands independent FR groups to the coordinator, one cloud session each
(directive 41); DIR defaults to FANOUT_MANIFESTS or /mnt/project-files/fanout.

The queue is PRODUCT.md on main: `proposed` FRs with `Depends:` and `Touches:` (fanout/product.py). Selection
is fanout/plan.py; the cap is `[fanout] sessions` in main's budgets.toml. Starting is fanout/start.py: the
launch command is `$FANOUT_LAUNCH` (default local headless `claude -p`). The selection case set is
fanout/cases.toml, run by fanout/tests/test_fanout.py. The frontend owns the queue and landing (directive 22):
fanout only starts sessions; each lands its own work with `land --auto`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TextIO

from fanout import hooks, manifest
from fanout.repo import Failed, Repo
from fanout.start import Launcher, spawn, start
from toolversion import banner


def run(cwd: Path, dry_run: bool, out: TextIO, launcher: Launcher = spawn, remote: str = "origin") -> int:
    repo = Repo.find(cwd, remote)
    if repo is None:
        out.write(f"fanout: {cwd} is not in a git repository\n")
        return 1
    repo.fetch()
    plan = repo.plan()
    out.write("".join(f"{line}\n" for line in plan.lines()))
    if dry_run or not plan.ready:
        return 0
    base = repo.base()
    failed = 0
    for fr in plan.ready:
        try:
            started = start(repo, fr, base, launcher)
        except Failed as error:
            failed += 1
            out.write(f"not started {fr.id}: {error}\n")
            continue
        out.write(
            f"started {fr.id}: {started.worktree} (pid {started.pid}, goal digest {started.digest}, "
            f"log {repo.common / 'fanout' / f'fr-{fr.number:03d}.log'})\n"
        )
    return 1 if failed else 0


def after_landing(cwd: Path, out: TextIO, launcher: Launcher = spawn, remote: str = "origin") -> int:
    try:
        code = run(cwd, dry_run=False, out=out, launcher=launcher, remote=remote)
    except (Failed, OSError) as error:
        out.write(f"fanout failed after the landing (the landing stands): {error}\n")
        return 0
    if code:
        out.write("fanout: some ready FRs did not start (the landing stands)\n")
    return 0


def run_manifest(args: argparse.Namespace, out: TextIO) -> int:
    if args.action == "validate":
        bad = 0
        for path in args.paths:
            _, problems = manifest.load(path)
            bad += bool(problems)
            out.write("".join(f"{line}\n" for line in problems) or f"{path}: valid\n")
        return 1 if bad else 0
    if args.action == "mark":
        problems = manifest.mark(args.path, args.group, args.state, args.session)
        out.write("".join(f"{line}\n" for line in problems) or f"{args.path}: {args.group} is {args.state}\n")
        return 1 if problems else 0
    if args.action == "new":
        if not manifest.REPO.match(args.repo):
            out.write(f"fanout manifest new: {args.repo!r} is not owner/name\n")
            return 2
        out.write(manifest.skeleton(args.repo, args.lead) + "\n")
        return 0
    folder = args.dir or manifest.manifest_dir()
    if not folder.is_dir():
        out.write(f"fanout manifest pending: {folder} is not a directory\n")
        return 1
    bad = 0
    for path in sorted(folder.glob("*.json")):
        doc, problems = manifest.load(path)
        if doc is None:
            bad += 1
            out.write("".join(f"skipped {path.name}: {line}\n" for line in problems))
            continue
        try:
            out.writelines(
                json.dumps({"manifest": str(path), **item.group}) + "\n" for item in manifest.startable(doc, path)
            )
            out.flush()
        except BrokenPipeError:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return 141
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fanout", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--version", action="version", version=banner("fanout"))
    parser.add_argument("--dry-run", action="store_true", help="print the plan; start nothing")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--repo", type=Path, default=None, help="a path in the repo (default: the current directory)")
    sub = parser.add_subparsers(dest="command")
    hook = sub.add_parser("hook")
    hook.add_argument("event", choices=["stop", "guard", "land"])
    plan = sub.add_parser("manifest", description=manifest.__doc__, formatter_class=argparse.RawTextHelpFormatter)
    actions = plan.add_subparsers(dest="action", required=True)
    validate = actions.add_parser("validate", help="check manifests; one line per problem, exit 1 if any")
    validate.add_argument("paths", nargs="+", type=Path)
    pending = actions.add_parser("pending", help="startable groups across DIR, one JSON line each (the coordinator)")
    pending.add_argument("--dir", type=Path, default=None)
    marking = actions.add_parser("mark", help="set one group's state (and session), locked and re-validated")
    marking.add_argument("path", type=Path)
    marking.add_argument("group")
    marking.add_argument("--state", required=True, choices=sorted(manifest.STATES))
    marking.add_argument("--session", default=None)
    new = actions.add_parser("new", help="print a skeleton to fill in; its placeholders fail validate until replaced")
    new.add_argument("repo")
    new.add_argument("--lead", required=True)
    args = parser.parse_args(argv)
    if args.command == "manifest":
        return run_manifest(args, sys.stdout)
    cwd = (args.repo or Path.cwd()).resolve()
    if args.command == "hook":
        if args.event == "land":
            return after_landing(cwd, sys.stdout, remote=args.remote)
        return hooks.run(args.event, sys.stdin.read(), sys.stdout)
    try:
        return run(cwd, args.dry_run, sys.stdout, remote=args.remote)
    except Failed as error:
        print(f"fanout: error: {error}")
        return 1
