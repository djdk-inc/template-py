"""landq: land queued branches unattended, under launchd, so no Claude or terminal process has to stay alive.

  landq install REPO QUEUE   copy QUEUE into the state dir, write the launchd agent and start it
  landq status REPO          STATUS, whether the agent is loaded, the end of the log
  landq stop REPO            unload the agent (the branch in flight is left as it was)
  landq run REPO             the runner itself (launchd calls this)

REPO is the main checkout; its name picks the state dir ~/.local/state/landq/<name>/ (queue, log, STATUS and one log
per branch step) and the agent inc.djdk.landq.<name>. QUEUE has one branch per line, `<branch> <live-eval command>` or
`<branch> -` for none; blank lines and # comments are skipped. Each branch needs a worktree. In order, per branch:
fetch, skip if already on origin/main, rebase, sync, live eval (skipped when every changed path matches skip_live;
waits for the device and retries a drop up to 3 tries), push with SSH keepalive (--force-with-lease), open the PR, run
`land`. A branch that fails is marked FAILED in STATUS with its log path and the queue moves on. A device that is not
ready is reported once (STATUS, log, one notification, one stderr line), then polled quietly. The queue unloads the
agent when done.

Config, in REPO's pyproject.toml:

  [tool.landq]
  skip_live = '(\\.md|\\.txt)$|^docs/'     regex over changed paths; all match: no live eval
  sync = "uv sync --frozen"               run after the rebase (this is the default)
  [tool.landq.device]
  name = "Pixel"
  ready = "adb get-state | grep -q device"   exits 0 when the device is usable
  hint = "plug in and unlock the Pixel"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TextIO

from landq import launchd
from landq.config import ConfigError, load
from landq.engine import Landq
from landq.queuefile import parse
from landq.runner import Runner, SubprocessRunner
from toolversion import banner

TAIL = 20


def tail(path: Path, lines: int) -> str:
    return "".join(path.read_text().splitlines(keepends=True)[-lines:]) if path.is_file() else ""


def name_of(repo: str) -> str:
    path = Path(repo)
    return path.resolve().name if path.is_dir() else repo


def main(
    argv: list[str] | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    runner: Runner | None = None,
    home: Path | None = None,
    poll: float = 15.0,
) -> int:
    parser = argparse.ArgumentParser(prog="landq", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--version", action="version", version=banner("landq"))
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("install", "status", "stop", "run"):
        p = sub.add_parser(command)
        p.add_argument("repo")
        if command == "install":
            p.add_argument("queue")
    args = parser.parse_args(argv)
    runner = runner or SubprocessRunner()
    base = home or Path.home()
    name = name_of(args.repo)
    state = launchd.state_dir(name, base)
    if args.command == "status":
        out.write((state / "STATUS").read_text() if (state / "STATUS").is_file() else "no STATUS yet\n")
        out.write("agent: loaded\n" if launchd.loaded(runner, name) else "agent: not loaded\n")
        out.write(tail(state / "log", TAIL))
        return 0
    if args.command == "stop":
        launchd.unload(runner, name, base)
        out.write(f"landq unloaded ({launchd.label(name)})\n")
        return 0
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        err.write(f"landq: {args.repo} is not a directory\n")
        return 2
    try:
        config = load(repo)
    except ConfigError as error:
        err.write(f"landq: {error}\n")
        return 2
    if args.command == "install":
        queue = Path(args.queue)
        if not queue.is_file():
            err.write(f"landq: {queue} is not a file\n")
            return 2
        result = launchd.install(runner, name, repo, queue, base)
        if result.code:
            err.write(f"landq: launchctl bootstrap failed: {result.out}")
            return 1
        out.write(f"landq started under launchd ({launchd.label(name)}); log: {state / 'log'}\n")
        return 0
    queue_file = state / "queue"
    engine = Landq(runner, repo, config, state, err=err, poll=poll)
    if not queue_file.is_file():
        engine.log(f"no queue at {queue_file}")
    else:
        engine.run(parse(queue_file.read_text()))
    launchd.unload(runner, name, base)
    return 0
