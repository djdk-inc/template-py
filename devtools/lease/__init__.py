"""lease: one job at a time on each shared physical device (directive 42).

lease acquire DEVICE --holder H --purpose P [--ttl S] [--wait S]   take the device, or wait up to S seconds for it
lease renew DEVICE --holder H [--ttl S]                            push the holder's expiry out
lease release DEVICE --holder H                                    free the device
lease status [DEVICE]                                              who holds what, until when
lease run DEVICE --holder H --purpose P [--ttl S] [--wait S] -- CMD...
                                                                   hold the device while CMD runs, renewed every
                                                                   ttl/3, released when CMD exits; exits with CMD's code

Devices are lease/devices.toml (`LEASE_DEVICES` overrides). Anything else is compute and is refused with exit 2:
compute is never queued. The store is `LEASE_DIR`, default ~/.local/state/djdk-leases, on the host that owns the
devices (lease/store.py). The holder is --holder or `LEASE_HOLDER`: a session or worker name that stays the same
from acquire to release. A lease taken by `acquire` lives until its --ttl (default 1800 s); `run` also ties it to its
own process and to CMD's: while CMD runs the device stays held, even if the `lease run` process itself is killed
(kill CMD to free it); once both are gone the device is free at once. CMD runs in its own process group, which is
stopped if `lease run` is interrupted. Exit codes: 0 done, 1 held by someone else or not yours, 2 not a shared
device or bad arguments.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TextIO

from lease.store import Lease, Refused, Store, default_dir, devices, now
from toolversion import banner

POLL_SECONDS = 5.0


def shown(lease: Lease) -> str:
    job = f", job pid {lease.job}" if lease.job else ""
    return f"{lease.device} held by {lease.holder} ({lease.purpose}) until {lease.expires}{job}"


def take(store: Store, device: str, holder: str, purpose: str, ttl: int, wait: float, pid: int, out: TextIO) -> Lease:
    deadline = time.monotonic() + wait
    announced = False
    while True:
        try:
            lease, replaced = store.acquire(device, holder, purpose, ttl, pid)
        except Refused as error:
            if time.monotonic() >= deadline:
                raise
            if not announced:
                out.write(f"waiting: {error}\n")
                out.flush()
                announced = True
            time.sleep(min(POLL_SECONDS, max(deadline - time.monotonic(), 0.1)))
            continue
        if replaced:
            out.write(f"took over a stale lease ({replaced})\n")
        out.write(f"LEASED {shown(lease)}\n")
        out.flush()
        return lease


def stop_group(child: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()


def terminated(signum: int, frame: object) -> None:
    raise SystemExit(128 + signum)


def hold_while(store: Store, lease: Lease, ttl: int, command: list[str], out: TextIO) -> int:
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(max(ttl / 3, 1)):
            try:
                store.renew(lease.device, lease.holder, ttl)
            except Refused as error:
                out.write(f"lease lost while running: {error}\n")
                out.flush()
                return

    beat = threading.Thread(target=heartbeat, daemon=True)
    beat.start()
    signal.signal(signal.SIGTERM, terminated)
    try:
        child = subprocess.Popen(command, start_new_session=True)
        try:
            store.adopt(lease.device, lease.holder, child.pid)
            code = child.wait()
        except BaseException:
            stop_group(child)
            raise
    except OSError as error:
        out.write(f"could not run {command[0]}: {error}\n")
        code = 127
    finally:
        stop.set()
        beat.join()
        store.release(lease.device, lease.holder)
        out.write(f"RELEASED {lease.device}\n")
    return code


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="lease", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--version", action="version", version=banner("lease"))
    parser.add_argument("--dir", type=Path, default=None, help="the lease store (default LEASE_DIR or ~/.local/state)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("acquire", "renew", "release", "run"):
        p = sub.add_parser(name)
        p.add_argument("device")
        p.add_argument("--holder", default=os.environ.get("LEASE_HOLDER"))
        if name in ("acquire", "run"):
            p.add_argument("--purpose", required=True)
            p.add_argument("--wait", type=float, default=0.0)
        if name in ("acquire", "renew", "run"):
            p.add_argument("--ttl", type=int, default=1800)
    status = sub.add_parser("status")
    status.add_argument("device", nargs="?")
    given = list(sys.argv[1:] if argv is None else argv)
    cut = given.index("--") if "--" in given else len(given)
    args = parser.parse_args(given[:cut])
    command = given[cut + 1 :]
    store = Store(args.dir or default_dir())
    known = devices()
    if args.command == "status":
        if args.device and args.device not in known:
            out.write(f"lease: {args.device!r} is not a shared device ({', '.join(sorted(known))}); nothing to show\n")
            return 2
        names = [args.device] if args.device else sorted(known)
        for name in names:
            lease = store.read(name)
            stale = lease.stale(now()) if lease else None
            out.write(f"{name}: free\n" if lease is None or stale else f"{name}: {shown(lease)}\n")
        return 0
    if args.device not in known:
        out.write(
            f"lease: {args.device!r} is not a shared device ({', '.join(sorted(known))}): plain compute is never "
            "queued, run it now (directive 42)\n"
        )
        return 2
    if not args.holder:
        out.write("lease: --holder or LEASE_HOLDER is required: name the session or worker that holds the device\n")
        return 2
    if getattr(args, "ttl", 1) < 1:
        out.write("lease: --ttl must be at least 1 second\n")
        return 2
    try:
        if args.command == "acquire":
            take(store, args.device, args.holder, args.purpose, args.ttl, args.wait, 0, out)
        elif args.command == "renew":
            out.write(f"RENEWED {shown(store.renew(args.device, args.holder, args.ttl))}\n")
        elif args.command == "release":
            if not store.release(args.device, args.holder):
                out.write(f"lease: {args.device} is not held by {args.holder}; nothing released\n")
                return 1
            out.write(f"RELEASED {args.device}\n")
        else:
            if not command:
                out.write("lease run: give the command after --\n")
                return 2
            lease = take(store, args.device, args.holder, args.purpose, args.ttl, args.wait, os.getpid(), out)
            return hold_while(store, lease, args.ttl, command, out)
    except Refused as error:
        out.write(f"lease: {error}\n")
        return 1
    except KeyboardInterrupt:
        out.write("lease: interrupted\n")
        return 130
    return 0
