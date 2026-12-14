"""The Mac worker: one root process, one loop per device, pulling jobs from the repos DK allows (directives 32, 40).

Config is TOML outside every repo, `MACJOB_CONFIG` or ~/.config/macjobs/worker.toml:

    devices = ["chrome", "pixel", "mac-screen", "compute"]   one loop each; compute is never leased
    repos = ["djdk-inc/shopping", "djdk-inc/groceries"]       the only repos it reads jobs from
    paused = ["djdk-inc/finances"]                            refused even when listed in repos
    workspace = "~/workspace/macjobs"                         its own clones and job worktrees
    remote = "https://github.com/{repo}.git"
    claude = "claude"
    permission_mode = "auto"                                  for prompt jobs, with main's settings only
    pass_env = []                                             extra environment names a job may see
    poll_seconds = 60

`remote` must hold `{repo}`; a local test can point it at `file:///path/remotes/{repo}.git`. The worker commits
nothing but needs a git identity for its notes (user.name and user.email in its git config, or GIT_AUTHOR_NAME and
GIT_COMMITTER_NAME with their _EMAIL partners in its environment). `lease_dir` (default LEASE_DIR or
~/.local/state/djdk-leases) is the device lease store it shares with `lease`. The workspace holds one clone per repo;
several worker processes on one workspace take turns on each clone through a file lock.

A job sees only PATH (the worker's own, as launchd or your shell set it), HOME, USER, LOGNAME, LANG, SHELL, TMPDIR,
the names in pass_env, and MACJOB_ID, MACJOB_DEVICE
and MACJOB_REPO. It runs in its own process group; on timeout the whole group is stopped and the answer's exit is
124. While it runs, its pid is recorded on the device lease, so the device stays held until it is gone even if the
worker dies. Each worker process holds leases under its own name (`macjob:<device>:<host>:<pid>`).

A job runs only when all hold: its repo is listed and not paused; it sits on that repo's branch it names; its
device is this loop's; its entry (or, for a prompt, `[prompt] devices`) is in macjobs.toml on origin/main and allows
this device. It runs at the commit that added it, in its own worktree, with a minimal environment, holding the
device's lease, and its answer goes back as a note. Nothing in a job file can add a repo, a command, a device, an
environment variable or a permission. A commit that adds more than one job file is refused whole, since the answer
is a note on that commit. A job whose device another holder has stays queued for the next pass. `worker --once`
makes one pass: it exits 1 when a repo could not be cloned or fetched, and 0 otherwise, even when a job was left
queued because its device was held. A job left `running` by a worker on this host that died is answered
`lost` (status exit 1) once its device lease is free, so the requester can enqueue it again; a compute job's own
process is not tracked, so it may still finish unanswered.
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import threading
import time
import tomllib
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast

from lease.store import Refused, Store, alive, default_dir, devices
from macjob.job import COMPUTE, CONFIG, Job, entries, parse
from macjob.repo import Found, GitFailed, fetch, found, git, note, put

BASE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "SHELL", "TMPDIR")
TAIL = 3000


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Config:
    devices: tuple[str, ...]
    repos: tuple[str, ...]
    paused: tuple[str, ...]
    workspace: Path
    remote: str
    claude: str
    permission_mode: str
    pass_env: tuple[str, ...]
    poll_seconds: float
    lease_dir: Path = field(default_factory=default_dir)


def config_path() -> Path:
    return Path(os.environ.get("MACJOB_CONFIG") or Path.home() / ".config" / "macjobs" / "worker.toml")


def load_config(path: Path) -> tuple[Config | None, list[str]]:
    try:
        raw = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return None, [f"{path}: no worker config; write one (see `macjob worker --help`)"]
    except tomllib.TOMLDecodeError as error:
        return None, [f"{path}: not TOML ({error})"]
    known = set(devices()) | {COMPUTE}
    problems: list[str] = []
    listed = cast(list[str], raw.get("devices") or [])
    problems += [f"{path}: {d!r} is not a device ({', '.join(sorted(known))})" for d in listed if d not in known]
    if not listed:
        problems.append(f"{path}: devices lists none")
    repos = cast(list[str], raw.get("repos") or [])
    if not repos:
        problems.append(f"{path}: repos lists none; a worker reads only the repos named here")
    if problems:
        return None, problems
    return (
        Config(
            tuple(listed),
            tuple(repos),
            tuple(cast(list[str], raw.get("paused") or [])),
            Path(os.path.expanduser(str(raw.get("workspace") or "~/workspace/macjobs"))),
            str(raw.get("remote") or "https://github.com/{repo}.git"),
            str(raw.get("claude") or "claude"),
            str(raw.get("permission_mode") or "auto"),
            tuple(cast(list[str], raw.get("pass_env") or [])),
            float(raw.get("poll_seconds") or 60),
            Path(os.path.expanduser(str(raw["lease_dir"]))) if raw.get("lease_dir") else default_dir(),
        ),
        [],
    )


def stop_group(child: subprocess.Popen[bytes]) -> None:
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()


@dataclass
class Worker:
    config: Config
    out: TextIO
    locks: dict[str, threading.Lock] = field(default_factory=lambda: dict[str, threading.Lock]())
    guard: threading.Lock = field(default_factory=threading.Lock)
    failed: bool = False

    def say(self, line: str) -> None:
        with self.guard:
            self.out.write(f"{stamp()} {line}\n")
            self.out.flush()

    @contextmanager
    def lock(self, repo: str) -> Generator[None]:
        """One writer per clone: a thread lock inside this worker, a file lock across worker processes."""
        with self.guard:
            inner = self.locks.setdefault(repo, threading.Lock())
        folder = self.config.workspace / ".locks"
        folder.mkdir(parents=True, exist_ok=True)
        with inner, (folder / f"{repo.replace('/', '__')}.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def clone(self, repo: str) -> Path:
        path = self.config.workspace / repo.replace("/", "__")
        if not (path / ".git").exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            git(["clone", "--quiet", "--no-checkout", self.config.remote.format(repo=repo), str(path)], path.parent)
        return path

    def allowed(self, repo: str) -> str | None:
        if repo in self.config.paused:
            return f"{repo} is paused on this Mac"
        if repo not in self.config.repos:
            return f"{repo} is not a repo this Mac's worker serves"
        return None

    def refuse(self, clone: Path, item: Found, problems: list[str]) -> None:
        answer = {"state": "refused", "problems": problems, "worker": socket.gethostname(), "at": stamp()}
        if put(clone, item.commit, answer, None):
            self.say(f"refused {item.branch}:{item.path}: {'; '.join(problems)}")

    def judge(self, clone: Path, repo: str, item: Found, device: str) -> tuple[Job | None, list[str], bool]:
        """(job, problems, mine): mine is False when another device's loop should answer it."""
        try:
            raw: object = json.loads(item.text)
        except json.JSONDecodeError as error:
            return None, [f"not JSON ({error})"], device == COMPUTE or COMPUTE not in self.config.devices
        job, problems = parse(raw, set(devices()))
        if job is None:
            return None, problems, device == COMPUTE or COMPUTE not in self.config.devices
        if job.device != device:
            return None, [], False
        name = item.path.rsplit("/", 1)[-1]
        if name != f"{job.id}.json":
            problems.append(f"the file is {name}, the job id is {job.id}")
        if job.repo != repo:
            problems.append(f"the job names {job.repo} but sits in {repo}")
        if job.ref != item.branch:
            problems.append(f"the job names branch {job.ref} but sits on {item.branch}")
        main = git(["show", f"refs/remotes/origin/main:{CONFIG}"], clone, check=False)
        if main.returncode != 0:
            problems.append(f"{repo} has no {CONFIG} on main; no Mac job can run there")
            return None, problems, True
        table, bad = entries(main.stdout)
        problems += bad
        if job.entry is not None:
            entry = table.get(job.entry)
            if entry is None:
                problems.append(f"entry {job.entry!r} is not in {CONFIG} on main")
            elif device not in entry.devices:
                problems.append(f"entry {job.entry!r} may not use {device} ({', '.join(entry.devices)})")
        else:
            allowed = cast(dict[str, Any], tomllib.loads(main.stdout).get("prompt", {})).get("devices", [])
            if device not in allowed:
                problems.append(f"prompt jobs may not use {device} in {repo} ([prompt] devices on main)")
        return (None if problems else job), problems, True

    def command(self, clone: Path, job: Job, scratch: Path) -> list[str]:
        if job.entry is not None:
            table, _ = entries(git(["show", f"refs/remotes/origin/main:{CONFIG}"], clone).stdout)
            return [*table[job.entry].command, *job.args]
        settings = git(["show", "refs/remotes/origin/main:.claude/settings.json"], clone, check=False)
        path = scratch / f"{job.id}.settings.json"
        path.write_text(settings.stdout if settings.returncode == 0 else "{}")
        return [
            self.config.claude,
            "-p",
            "--setting-sources",
            "user",
            "--settings",
            str(path),
            "--permission-mode",
            self.config.permission_mode,
            job.prompt or "",
        ]

    def environment(self, job: Job) -> dict[str, str]:
        names = (*BASE_ENV, *self.config.pass_env)
        env = {k: os.environ[k] for k in names if k in os.environ}
        return {**env, "MACJOB_ID": job.id, "MACJOB_DEVICE": job.device, "MACJOB_REPO": job.repo}

    def run_one(self, repo: str, clone: Path, item: Found, job: Job) -> None:
        holder = f"macjob:{job.device}:{socket.gethostname()}:{os.getpid()}"
        store = Store(self.config.lease_dir)
        if job.device != COMPUTE:
            try:
                store.acquire(job.device, holder, f"{repo} {job.id}", job.timeout + 120, os.getpid())
            except Refused as error:
                self.say(f"waiting for {job.device}: {error}")
                return
        try:
            with self.lock(repo):
                claim = {"state": "running", "worker": holder, "claim": uuid.uuid4().hex, "started": stamp()}
                claimed = put(clone, item.commit, claim, None)
            if not claimed:
                return
            started = stamp()
            self.say(f"running {repo} {job.id} on {job.device}")
            code, tail = self.execute(repo, clone, item, job, None if job.device == COMPUTE else holder)
            answer = {
                "state": "done",
                "exit": code,
                "started": started,
                "finished": stamp(),
                "worker": holder,
                "claim": claim["claim"],
                "output_tail": tail,
            }
            with self.lock(repo):
                put(clone, item.commit, answer, "running")
            self.say(f"done {repo} {job.id}: exit {code}")
        finally:
            if job.device != COMPUTE:
                store.release(job.device, holder)

    def execute(self, repo: str, clone: Path, item: Found, job: Job, holder: str | None) -> tuple[int, str]:
        jobs = self.config.workspace / ".jobs"
        logs = self.config.workspace / ".logs"
        jobs.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        tree = jobs / f"{repo.replace('/', '__')}--{job.id}"
        log = logs / f"{job.id}.log"
        with self.lock(repo):
            git(["worktree", "add", "--quiet", "--force", "--detach", str(tree), item.commit], clone)
        try:
            argv = self.command(clone, job, jobs)
            with log.open("w") as handle:
                try:
                    child = subprocess.Popen(
                        argv,
                        cwd=tree,
                        env=self.environment(job),
                        stdin=subprocess.DEVNULL,
                        stdout=handle,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                except OSError as error:
                    handle.write(f"\nmacjob: could not start {argv[0]}: {error}\n")
                    code = 127
                else:
                    try:
                        if holder is not None:
                            Store(self.config.lease_dir).adopt(job.device, holder, child.pid)
                        code = child.wait(timeout=job.timeout)
                    except subprocess.TimeoutExpired:
                        stop_group(child)
                        handle.write(f"\nmacjob: stopped after {job.timeout} s\n")
                        code = 124
                    except BaseException:
                        stop_group(child)
                        raise
        finally:
            with self.lock(repo):
                git(["worktree", "remove", "--force", str(tree)], clone, check=False)
        return code, log.read_text(errors="replace")[-TAIL:]

    def lost(self, clone: Path, item: Found, device: str) -> int:
        """Answer a job left `running` by a worker on this host that died; 1 if it was answered."""
        current = note(clone, item.commit) or {}
        parts = str(current.get("worker", "")).split(":")
        if current.get("state") != "running" or len(parts) != 4 or parts[1] != device:
            return 0
        if parts[2] != socket.gethostname() or not parts[3].isdigit() or alive(int(parts[3])):
            return 0
        if device != COMPUTE:
            lease = Store(self.config.lease_dir).read(device)
            if lease is not None and lease.holder == current["worker"] and lease.stale(datetime.now(UTC)) is None:
                return 0
        answer = {
            "state": "lost",
            "reason": f"worker {current['worker']} died while the job ran; enqueue it again",
            "worker": current["worker"],
            "at": stamp(),
        }
        if put(clone, item.commit, answer, "running"):
            self.say(f"lost {item.branch}:{item.path}: its worker died")
            return 1
        return 0

    def sweep(self, device: str) -> int:
        """One pass over every allowed repo for this device's jobs. Returns how many jobs it ran or answered."""
        handled = 0
        for repo in self.config.repos:
            if self.allowed(repo):
                continue
            try:
                with self.lock(repo):
                    clone = self.clone(repo)
                    fetch(clone)
                    every = found(clone)
                    items = [i for i in every if note(clone, i.commit) is None]
                    for item in every:
                        handled += self.lost(clone, item, device)
                for item in items:
                    siblings = sorted(i.path for i in every if i.commit == item.commit)
                    with self.lock(repo):
                        if len(siblings) > 1:
                            job, mine = None, device == COMPUTE or COMPUTE not in self.config.devices
                            reason = (
                                f"commit {item.commit[:12]} adds {len(siblings)} job files ({', '.join(siblings)}); "
                                "the answer is a note on the commit, so each job needs its own commit "
                                "(`macjob enqueue` makes one); none of them ran"
                            )
                            problems = [reason]
                        else:
                            job, problems, mine = self.judge(clone, repo, item, device)
                        if mine and problems:
                            self.refuse(clone, item, problems)
                            handled += 1
                    if job is not None:
                        self.run_one(repo, clone, item, job)
                        handled += 1
            except GitFailed as error:
                self.failed = True
                self.say(f"{repo}: {error}")
        return handled

    def loop(self, device: str, stop: threading.Event) -> None:
        while not stop.is_set():
            self.sweep(device)
            stop.wait(self.config.poll_seconds)


def serve(
    config: Config, out: TextIO, once: bool, only: str | None = None, sleep: Callable[[float], None] = time.sleep
) -> int:
    worker = Worker(config, out)
    chosen = [only] if only else list(config.devices)
    if once:
        for device in chosen:
            worker.sweep(device)
        return 1 if worker.failed else 0
    stop = threading.Event()
    threads = [threading.Thread(target=worker.loop, args=(d, stop), name=f"macjob-{d}", daemon=True) for d in chosen]
    for t in threads:
        t.start()
    worker.say(f"serving {', '.join(chosen)} for {', '.join(config.repos)}")
    try:
        while any(t.is_alive() for t in threads):
            sleep(1)
    except KeyboardInterrupt:
        stop.set()
    return 0
