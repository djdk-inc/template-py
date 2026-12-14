"""The lease store: one JSON file per device in a directory on the host that owns the devices (directive 42).

A lease is `<dir>/<device>.json`: holder, purpose, host, pid, job, acquired, expires. Every change is a
compare-and-swap done under `fcntl.flock` on `<dir>/<device>.lock`, held only for the read-compare-write, so the
kernel drops it if the process dies and no mutex can go stale. `job` is the process actually driving the device
(`lease run`'s command, a Mac job): while it is alive on this host the lease holds, expired or not, because the
device is still in use; kill it to free the device. Otherwise a lease is free when its file is absent, its `expires`
has passed, or its holder is a process on this host that no longer exists. Writes go to a temp file and rename.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEVICES = HERE / "devices.toml"


def default_dir() -> Path:
    found = os.environ.get("LEASE_DIR")
    if found:
        return Path(found)
    return Path.home() / ".local" / "state" / "djdk-leases"


def devices(path: Path | None = None) -> dict[str, str]:
    source = path or Path(os.environ.get("LEASE_DEVICES") or DEVICES)
    table = tomllib.loads(source.read_text()).get("device", {})
    return {name: str(entry.get("what", "")) for name, entry in table.items()}


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


@dataclass(frozen=True)
class Lease:
    device: str
    holder: str
    purpose: str
    host: str
    pid: int
    acquired: str
    expires: str
    job: int = 0

    def stale(self, at: datetime) -> str | None:
        here = self.host == socket.gethostname()
        if here and self.job > 0:
            return None if alive(self.job) else f"its job process {self.job} on {self.host} is gone"
        if parse_stamp(self.expires) <= at:
            return f"expired at {self.expires}"
        if self.host == socket.gethostname() and self.pid > 0 and not alive(self.pid):
            return f"holder process {self.pid} on {self.host} is gone"
        return None


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not zombie(pid)


def zombie(pid: int) -> bool:
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            return stat.read_text().rsplit(")", 1)[-1].split()[0] == "Z"
        except (OSError, IndexError):
            return False
    try:
        shown = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return shown.stdout.strip().startswith("Z")


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Store:
    root: Path

    def path(self, device: str) -> Path:
        return self.root / f"{device}.json"

    @contextmanager
    def locked(self, device: str) -> Generator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / f"{device}.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def read(self, device: str) -> Lease | None:
        path = self.path(device)
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, OSError) as error:
            raise Refused(f"{path} is unreadable ({error}); fix or remove it by hand") from error
        return Lease(
            str(data["device"]),
            str(data["holder"]),
            str(data["purpose"]),
            str(data["host"]),
            int(data["pid"]),
            str(data["acquired"]),
            str(data["expires"]),
            int(data.get("job", 0)),
        )

    def write(self, lease: Lease) -> None:
        path = self.path(lease.device)
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(asdict(lease), indent=2) + "\n")
        os.replace(temp, path)

    def acquire(self, device: str, holder: str, purpose: str, ttl: int, pid: int) -> tuple[Lease, str | None]:
        """Take the device or raise Refused naming the holder. Returns the lease and what it replaced, if stale."""
        at = now()
        with self.locked(device):
            current = self.read(device)
            replaced = None
            if current is not None:
                reason = current.stale(at)
                if current.holder == holder and reason is None:
                    reason = "renewed by its holder"
                if reason is None:
                    raise Refused(f"{device} is held by {current.holder} ({current.purpose}) until {current.expires}")
                replaced = f"{current.holder}: {reason}"
            lease = Lease(
                device, holder, purpose, socket.gethostname(), pid, stamp(at), stamp(at + timedelta(seconds=ttl))
            )
            self.write(lease)
            return lease, replaced

    def renew(self, device: str, holder: str, ttl: int) -> Lease:
        at = now()
        with self.locked(device):
            current = self.read(device)
            if current is None or current.holder != holder:
                owner = "nobody" if current is None else current.holder
                raise Refused(f"{device} is held by {owner}, not {holder}: renew refused")
            if current.stale(at):
                raise Refused(f"{device}: the lease of {holder} already lapsed ({current.stale(at)}); acquire again")
            lease = replace(current, expires=stamp(at + timedelta(seconds=ttl)))
            self.write(lease)
            return lease

    def adopt(self, device: str, holder: str, job: int) -> Lease:
        """Record the process that drives the device, so the lease outlives a killed runner while the job runs."""
        with self.locked(device):
            current = self.read(device)
            if current is None or current.holder != holder:
                owner = "nobody" if current is None else current.holder
                raise Refused(f"{device} is held by {owner}, not {holder}")
            lease = replace(current, job=job)
            self.write(lease)
            return lease

    def release(self, device: str, holder: str) -> bool:
        """Free the device if this holder has it. False when it was not held by this holder."""
        with self.locked(device):
            current = self.read(device)
            if current is None or current.holder != holder:
                return False
            self.path(device).unlink()
            return True
