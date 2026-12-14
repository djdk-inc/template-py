"""macjob: cloud sessions hand Mac work to a pull-based worker on the Mac, so nobody messages a Mac session (directive 43).

In the job's repo, on your own branch:
  macjob enqueue --device D --requested-by NAME (--entry E [-- ARGS...] | --prompt TEXT) [--timeout S] [--no-push]
                                  write .macjobs/<id>.json, commit it alone, push the branch (the gate runs); prints the id
  macjob status ID                the answer: exit 0 done and green, 1 done red, refused or lost, 2 no such job on this
                                  branch (check out the branch that enqueued it), 3 not answered yet
  macjob wait ID [--timeout S]    poll status every 20 s until answered or S passes; same exit codes

On the Mac, once (DK):
  macjob install [--print]        write the launchd agent that starts `macjob worker` at login and keeps it alive
  macjob worker [--once] [--device D]   the root worker process: one loop per device in its config

D is a shared device from lease/devices.toml or "compute". E is an entry in the repo's macjobs.toml on main,
which is the only list of what the Mac may run for that repo:

  [entry.cart-check]
  command = ["uv", "run", "python", "-m", "shopping.cart", "--check"]   run at the job's commit; job args appended
  devices = ["chrome"]                                                  devices this entry may hold
  [prompt]
  devices = ["compute"]          optional: allows --prompt jobs (claude -p with main's .claude/settings.json)

enqueue fetches origin/main first and refuses an entry, a prompt or a device main does not allow. It cannot see the
Mac's worker config, so a job in a repo the worker does not serve or has paused stays unanswered (status exit 3); a job a branch adds for
itself is refused by the worker too. The answer is a git note on the job's commit in refs/notes/macjobs.
Worker config, environment and limits: `macjob worker --help`. Schema: macjob/job.py.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast

from lease.store import devices
from macjob.job import COMPUTE, CONFIG, FOLDER, MAX_TIMEOUT, MIN_TIMEOUT, NOTES, SCHEMA, entries, parse
from macjob.repo import GitFailed, fetch_notes, git, note
from macjob.worker import config_path, load_config, serve
from toolversion import banner

REMOTE = re.compile(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
LABEL = "com.djdk.macjob"


def repo_of(top: Path) -> str | None:
    url = git(["remote", "get-url", "origin"], top, check=False).stdout.strip()
    match = REMOTE.search(url)
    return f"{match.group(1)}/{match.group(2)}" if match else None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "job"


def enqueue(args: argparse.Namespace, rest: list[str], out: TextIO) -> int:
    top_text = git(["rev-parse", "--show-toplevel"], Path.cwd(), check=False).stdout.strip()
    if not top_text:
        out.write("macjob enqueue: run it inside the job's repo\n")
        return 2
    top = Path(top_text)
    branch = git(["symbolic-ref", "--quiet", "--short", "HEAD"], top, check=False).stdout.strip()
    repo = repo_of(top)
    if not branch or branch in ("main", "master"):
        out.write("macjob enqueue: check out your own branch; a job never sits on main\n")
        return 2
    if repo is None:
        out.write("macjob enqueue: origin is not a GitHub owner/name remote\n")
        return 2
    when = datetime.now(UTC)
    ident = f"{when.strftime('%Y%m%dt%H%M%Sz')}-{slug(args.entry or 'prompt')}-{secrets.token_hex(2)}"
    doc = {
        "schema": SCHEMA,
        "id": ident,
        "repo": repo,
        "ref": branch,
        "device": args.device,
        "entry": args.entry,
        "args": rest if args.entry else [],
        "prompt": args.prompt,
        "requested_by": args.requested_by,
        "requested_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timeout": args.timeout,
    }
    job, problems = parse(doc, set(devices()))
    if args.prompt and rest:
        problems.append("job: a prompt job takes no args")
    git(["fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"], top, check=False)
    main = git(["show", f"refs/remotes/origin/main:{CONFIG}"], top, check=False)
    if job is not None and main.returncode == 0:
        table, bad = entries(main.stdout)
        problems += bad
        if job.entry and job.entry not in table:
            problems.append(
                f"entry {job.entry!r} is not in {CONFIG} on origin/main ({', '.join(sorted(table)) or 'none'})"
            )
        elif job.entry and job.device not in table[job.entry].devices:
            problems.append(f"entry {job.entry!r} may not use {job.device}")
        elif not job.entry and job.device not in prompt_devices(main.stdout):
            problems.append(
                f"prompt jobs may not use {job.device} in {repo} ([prompt] devices in {CONFIG} on origin/main)"
            )
    elif job is not None:
        problems.append(f"{repo} has no {CONFIG} on origin/main (fetch it, or land one first); the worker would refuse")
    if problems:
        out.write("".join(f"macjob enqueue: {p}\n" for p in problems))
        return 1
    path = top / FOLDER / f"{ident}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n")
    relative = str(path.relative_to(top))
    git(["add", "--", relative], top)
    git(["commit", "--quiet", "-m", f"macjob: {ident} ({args.device})", "--", relative], top)
    if not args.no_push:
        pushed = subprocess.run(["git", "push", "--quiet", "-u", "origin", "HEAD"], cwd=top, check=False)
        if pushed.returncode != 0:
            out.write(
                f"macjob enqueue: committed {relative} but the push failed; push the branch, then the worker sees it\n"
            )
            return 1
    out.write(f"{ident}\n")
    return 0


def answer(ident: str, top: Path) -> tuple[int, dict[str, object] | None]:
    fetch_notes(top)
    path = f"{FOLDER}/{ident}.json"
    commit = git(["log", "-1", "--format=%H", "--diff-filter=A", "HEAD", "--", path], top).stdout.strip()
    if not commit:
        return 2, None
    found = note(top, commit)
    if found is None or found.get("state") == "running":
        return 3, found
    return (0 if found.get("state") == "done" and found.get("exit") == 0 else 1), found


def prompt_devices(text: str) -> list[str]:
    try:
        allowed = cast(dict[str, Any], tomllib.loads(text).get("prompt", {})).get("devices", [])
    except tomllib.TOMLDecodeError:
        return []
    return [d for d in cast(list[object], allowed) if isinstance(d, str)] if isinstance(allowed, list) else []


def status(ident: str, out: TextIO) -> int:
    top = Path(git(["rev-parse", "--show-toplevel"], Path.cwd()).stdout.strip())
    code, found = answer(ident, top)
    if code == 2:
        out.write(f"macjob: no job {ident} on this branch\n")
    else:
        out.write(json.dumps(found or {"state": "queued"}, indent=2) + "\n")
    return code


PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key><array><string>{binary}</string><string>worker</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def install(show: bool, out: TextIO) -> int:
    binary = shutil.which("macjob") or ""
    _, problems = load_config(config_path())
    if not binary:
        problems.append(
            "macjob is not on PATH: run the setup script from the Artifact Registry, which installs the pinned devtools"
        )
    if problems:
        out.write("".join(f"macjob install: {p}\n" for p in problems))
        return 1
    home = Path.home()
    body = PLIST.format(label=LABEL, binary=binary, log=home / "Library" / "Logs" / "macjob.log")
    target = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    if show:
        out.write(body)
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body)
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=False, capture_output=True)
    loaded = subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=False)
    out.write(f"installed {target}; worker log {home / 'Library' / 'Logs' / 'macjob.log'}\n")
    return loaded.returncode


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="macjob", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--version", action="version", version=banner("macjob"))
    sub = parser.add_subparsers(dest="command", required=True)
    queue = sub.add_parser("enqueue")
    queue.add_argument("--device", required=True)
    queue.add_argument("--requested-by", required=True)
    queue.add_argument("--timeout", type=int, default=1800)
    queue.add_argument("--no-push", action="store_true")
    kind = queue.add_mutually_exclusive_group(required=True)
    kind.add_argument("--entry")
    kind.add_argument("--prompt")
    for name in ("status", "wait"):
        p = sub.add_parser(name)
        p.add_argument("id")
        if name == "wait":
            p.add_argument("--timeout", type=float, default=3600)
    import macjob.worker as worker_module

    work = sub.add_parser("worker", description=worker_module.__doc__, formatter_class=argparse.RawTextHelpFormatter)
    work.add_argument("--once", action="store_true")
    work.add_argument("--device", default=None)
    inst = sub.add_parser("install")
    inst.add_argument("--print", dest="show", action="store_true")
    given = list(sys.argv[1:] if argv is None else argv)
    cut = given.index("--") if "--" in given else len(given)
    args = parser.parse_args(given[:cut])
    rest = given[cut + 1 :]
    try:
        if args.command == "enqueue":
            if not MIN_TIMEOUT <= args.timeout <= MAX_TIMEOUT:
                out.write(f"macjob enqueue: --timeout is {MIN_TIMEOUT} to {MAX_TIMEOUT} seconds\n")
                return 2
            if args.device != COMPUTE and args.device not in devices():
                out.write(f"macjob enqueue: {args.device!r} is not {COMPUTE!r} or a shared device\n")
                return 2
            return enqueue(args, rest, out)
        if args.command == "status":
            return status(args.id, out)
        if args.command == "wait":
            deadline = time.monotonic() + args.timeout
            top = Path(git(["rev-parse", "--show-toplevel"], Path.cwd()).stdout.strip())
            while True:
                code, found = answer(args.id, top)
                if code == 2:
                    out.write(f"macjob: no job {args.id} on this branch\n")
                    return code
                if code != 3 or time.monotonic() >= deadline:
                    out.write(json.dumps(found or {"state": "queued"}, indent=2) + "\n")
                    return code
                time.sleep(max(0.0, min(20.0, deadline - time.monotonic())))
        if args.command == "install":
            return install(args.show, out)
        config, problems = load_config(config_path())
        if config is None:
            out.write("".join(f"macjob worker: {p}\n" for p in problems))
            return 1
        if args.device and args.device not in config.devices:
            out.write(f"macjob worker: {args.device} is not in the config's devices\n")
            return 2
        return serve(config, out, args.once, args.device)
    except GitFailed as error:
        out.write(f"macjob: {error}\n")
        return 1


__all__ = ["NOTES", "main"]
