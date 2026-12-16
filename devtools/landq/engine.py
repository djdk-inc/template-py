"""The runner: lands each queued branch in order and never dies silently."""

from __future__ import annotations

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from landq.config import Config
from landq.queuefile import Entry
from landq.runner import Runner, shell

SSH = "ssh -o ServerAliveInterval=30 -o ServerAliveCountMax=20"
TRIES = 3
SKIPPED = "skipped (docs/text/skills/evals only)"
SIGNATURE = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


def safe(branch: str) -> str:
    return branch.replace("/", "__")


class Landq:
    def __init__(
        self,
        runner: Runner,
        repo: Path,
        config: Config,
        state: Path,
        err: TextIO = sys.stderr,
        poll: float = 15.0,
        watch: float = 10.0,
    ) -> None:
        self.runner = runner
        self.repo = repo
        self.config = config
        self.state = state
        self.err = err
        self.poll = poll
        self.watch = watch
        self.results: list[str] = []
        self.reported = False
        state.mkdir(parents=True, exist_ok=True)

    def log(self, message: str) -> None:
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (self.state / "log").open("a") as handle:
            handle.write(f"{stamp} {message}\n")

    def status(self, current: str) -> None:
        (self.state / "STATUS").write_text("\n".join([current, *self.results]) + "\n")

    def alert(self, message: str) -> None:
        self.log(f"!!! {message}")
        self.notify(message)
        self.err.write(f"landq {self.repo.name}: {message}\n")
        self.err.flush()

    def notify(self, message: str) -> None:
        text = message.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{text}" with title "landq {self.repo.name}" sound name "Basso"'
        self.runner.run(["osascript", "-e", script])

    def path(self, kind: str, branch: str) -> Path:
        return self.state / f"{kind}-{safe(branch)}.log"

    def git(self, tree: Path, *args: str, log: Path | None = None) -> tuple[int, str]:
        result = self.runner.run(["git", "-C", str(tree), *args], log=log)
        return result.code, result.out

    def fail(self, branch: str, reason: str, log: Path | None = None) -> str:
        message = f"FAILED {branch}: {reason}" + (f" (log {log})" if log else "")
        self.results.append(message)
        self.alert(message)
        return "failed"

    def ready(self) -> bool:
        device = self.config.device
        return device is None or self.runner.run(shell(device.ready)).code == 0

    def outage(self, message: str) -> None:
        if not self.reported:
            self.reported = True
            self.log(message)
            self.notify(message)
            self.err.write(f"landq {self.repo.name}: {message}\n")
            self.err.flush()

    def hint(self) -> str:
        device = self.config.device
        return f" ({device.hint})" if device and device.hint else ""

    def wait_for_device(self, branch: str) -> None:
        device = self.config.device
        if device is None:
            return
        if self.ready():
            self.back(branch)
            return
        message = f"WAITING {branch}: {device.name} not ready{self.hint()}"
        self.status(message)
        self.outage(message)
        while True:
            self.runner.sleep(self.poll)
            if self.ready():
                self.back(branch)
                return

    def back(self, branch: str) -> None:
        if self.reported:
            self.reported = False
            self.log(f"{self.config.device.name if self.config.device else 'device'} ready again, continuing {branch}")

    def lost(self, branch: str) -> None:
        device = self.config.device
        if device is not None:
            self.outage(f"DEVICE LOST {branch}: {device.name} dropped mid-eval{self.hint()}")

    def worktree(self, branch: str) -> Path | None:
        _, out = self.git(self.repo, "worktree", "list", "--porcelain")
        current: str | None = None
        for line in out.splitlines():
            if line.startswith("worktree "):
                current = line[len("worktree ") :]
            elif line == f"branch refs/heads/{branch}" and current:
                return Path(current)
        return None

    def landed(self, tree: Path) -> bool:
        _, out = self.git(tree, "cherry", "origin/main", "HEAD")
        return not any(line.startswith("+") for line in out.splitlines())

    def skip_live(self, tree: Path) -> bool:
        pattern = self.config.skip_live
        if pattern is None:
            return False
        _, out = self.git(tree, "diff", "--name-only", "origin/main...HEAD")
        changed = [line for line in out.splitlines() if line]
        return bool(changed) and all(pattern.search(line) for line in changed)

    def live_eval(self, branch: str, tree: Path, command: str) -> bool:
        out = self.path("live", branch)
        for attempt in range(1, TRIES + 1):
            self.wait_for_device(branch)
            self.status(f"{branch}: live eval {command} (try {attempt})")
            stop = threading.Event()
            watcher = threading.Thread(target=self.watching, args=(branch, stop), daemon=True)
            watcher.start()
            result = self.runner.run(shell(command), cwd=tree, log=out)
            stop.set()
            watcher.join()
            self.log(f"{branch}: live eval exit {result.code} (try {attempt})")
            if result.code == 0:
                return True
            device = self.config.device
            if device is None or not (self.reported or not self.ready()):
                self.fail(branch, f"live eval `{command}` failed", out)
                return False
            self.lost(branch)
        name = self.config.device.name if self.config.device else "device"
        self.fail(branch, f"the {name} dropped in all {TRIES} tries of `{command}`", out)
        return False

    def watching(self, branch: str, stop: threading.Event) -> None:
        while self.config.device is not None and not stop.is_set():
            if not self.ready():
                self.lost(branch)
            stop.wait(self.watch)

    def pull_request(self, branch: str, tree: Path, live: str) -> tuple[bool, str]:
        view = self.runner.run(["gh", "pr", "view", branch, "--json", "url", "-q", ".url"], cwd=tree)
        if view.code == 0 and view.out.strip():
            return True, view.out.strip().splitlines()[-1]
        _, subjects = self.git(tree, "log", "--reverse", "--format=%s", "origin/main..HEAD")
        _, bodies = self.git(tree, "log", "--reverse", "--format=%b%x1e", "origin/main..HEAD")
        kept: list[str] = []
        for body in bodies.split("\x1e"):
            lines = [line for line in body.strip().splitlines() if not line.startswith("Co-Authored-By")]
            if text := "\n".join(lines).strip():
                kept.append(text)
        body = "\n\n".join([*kept, f"Live eval: {live}", SIGNATURE])
        title = subjects.splitlines()[0] if subjects.strip() else branch
        created = self.runner.run(
            ["gh", "pr", "create", "--head", branch, "--base", "main", "--title", title, "--body-file", "-"],
            cwd=tree,
            stdin=body + "\n",
            log=self.path("pr", branch),
        )
        return created.code == 0, created.out.strip().splitlines()[-1] if created.out.strip() else ""

    def one(self, entry: Entry) -> str:
        branch = entry.branch
        self.status(f"{branch}: start")
        tree = self.worktree(branch)
        if tree is None:
            return self.fail(branch, "no worktree has this branch")
        code, _ = self.git(tree, "fetch", "-q", "origin", log=self.path("fetch", branch))
        if code:
            return self.fail(branch, "git fetch failed", self.path("fetch", branch))
        if self.landed(tree):
            self.log(f"{branch}: already on origin/main, skipped")
            self.results.append(f"SKIPPED {branch}: already on origin/main")
            return "skipped"
        # A branch already on origin is never rewritten (no force push); land stacks it on main instead.
        code, out = self.git(tree, "ls-remote", "--heads", "origin", f"refs/heads/{branch}")
        if code == 0 and not out.strip():
            self.status(f"{branch}: rebase")
            code, _ = self.git(tree, "rebase", "-q", "origin/main", log=self.path("rebase", branch))
            if code:
                self.git(tree, "rebase", "--abort")
                return self.fail(branch, "rebase on origin/main conflicts", self.path("rebase", branch))
        self.status(f"{branch}: {self.config.sync}")
        if self.runner.run(shell(self.config.sync), cwd=tree, log=self.path("sync", branch)).code:
            return self.fail(branch, f"`{self.config.sync}` failed", self.path("sync", branch))
        if self.skip_live(tree):
            live = SKIPPED
            self.log(f"{branch}: {SKIPPED}")
        elif entry.live is None:
            return self.fail(branch, "changes code but its queue line names no live eval")
        elif self.live_eval(branch, tree, entry.live):
            live = f"PASS `{entry.live}`"
        else:
            return "failed"
        self.status(f"{branch}: push (the gate runs)")
        pushed = self.runner.run(
            ["git", "push", "origin", f"HEAD:refs/heads/{branch}"],
            cwd=tree,
            env={"GIT_SSH_COMMAND": SSH},
            log=self.path("push", branch),
        )
        if pushed.code:
            return self.fail(branch, f"push failed (exit {pushed.code})", self.path("push", branch))
        ok, url = self.pull_request(branch, tree, live)
        if not ok:
            return self.fail(branch, "could not open the PR", self.path("pr", branch))
        self.log(f"{branch}: PR {url}")
        self.status(f"{branch}: land")
        landed = self.runner.run(["land", branch], cwd=tree, log=self.path("land", branch))
        if landed.code:
            return self.fail(branch, f"land failed (exit {landed.code})", self.path("land", branch))
        self.git(tree, "fetch", "-q", "origin")
        _, sha = self.git(tree, "rev-parse", "--short", "origin/main")
        self.log(f"{branch}: LANDED, main {sha.strip()}")
        self.results.append(f"LANDED {branch}: {url}")
        return "landed"

    def run(self, entries: list[Entry]) -> dict[str, str]:
        self.log(f"landq started, queue: {' '.join(e.branch for e in entries)}")
        outcomes: dict[str, str] = {}
        for entry in entries:
            outcomes[entry.branch] = self.one(entry)
        counts = {kind: list(outcomes.values()).count(kind) for kind in ("landed", "skipped", "failed")}
        summary = f"DONE: {counts['landed']} landed, {counts['skipped']} skipped, {counts['failed']} failed"
        self.status(summary)
        self.log(summary)
        self.notify(summary)
        return outcomes
