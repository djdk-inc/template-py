"""lease's case set and its races, through the real CLI on a temp store."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest

from lease.store import alive, zombie

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES: list[dict[str, Any]] = tomllib.loads((HERE.parent / "cases.toml").read_text())["case"]
CODES = {"pass": 0, "fail": 1, "deny": 2}


def cli(store: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    full = {**os.environ, "LEASE_DIR": str(store), "PYTHONPATH": str(ROOT), **(env or {})}
    full.pop("LEASE_HOLDER", None)
    return subprocess.run([sys.executable, "-m", "lease", *args], env=full, capture_output=True, text=True, check=False)


def holder(store: Path, device: str) -> str | None:
    path = store / f"{device}.json"
    return json.loads(path.read_text())["holder"] if path.exists() else None


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case(case: dict[str, Any], tmp_path: Path) -> None:
    result: subprocess.CompletedProcess[str] | None = None
    for step in case["input"]["steps"]:
        if step[0] == "sleep":
            time.sleep(float(step[1]))
            continue
        result = cli(tmp_path, *step)
    assert result is not None
    assert result.returncode == CODES[case["expect"]], result.stdout
    reason = case.get("reason", "")
    if reason.startswith(("holder stays ", "holder becomes ")):
        device = next(s[1] for s in case["input"]["steps"] if s[0] == "acquire")
        assert holder(tmp_path, device) == reason.split()[-1]


def test_racing_holders_get_exactly_one_lease(tmp_path: Path) -> None:
    env = {**os.environ, "LEASE_DIR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    racers = [
        subprocess.Popen(
            [sys.executable, "-m", "lease", "acquire", "pixel", "--holder", f"h{i}", "--purpose", "race"],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        )
        for i in range(16)
    ]
    codes = [r.wait() for r in racers]
    assert sorted(codes) == [0] + [1] * 15
    winner = f"h{codes.index(0)}"
    assert holder(tmp_path, "pixel") == winner


def test_run_holds_the_device_only_while_its_command_runs(tmp_path: Path) -> None:
    marker = tmp_path / "seen"
    script = f"import json,pathlib; pathlib.Path({str(marker)!r}).write_text(json.loads(pathlib.Path({str(tmp_path / 'chrome.json')!r}).read_text())['holder']); raise SystemExit(7)"
    result = cli(tmp_path, "run", "chrome", "--holder", "w", "--purpose", "t", "--", sys.executable, "-c", script)
    assert result.returncode == 7
    assert marker.read_text() == "w"
    assert holder(tmp_path, "chrome") is None


def test_a_killed_runner_keeps_the_device_while_its_job_runs_and_frees_it_when_the_job_is_gone(tmp_path: Path) -> None:
    env = {**os.environ, "LEASE_DIR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    runner = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "lease",
            "run",
            "pixel",
            "--holder",
            "w",
            "--purpose",
            "t",
            "--ttl",
            "1",
            "--",
            "sleep",
            "30",
        ],
        env=env,
    )
    job = 0
    for _ in range(100):
        path = tmp_path / "pixel.json"
        lease: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
        job = int(lease.get("job", 0))
        if job:
            break
        time.sleep(0.05)
    assert job and holder(tmp_path, "pixel") == "w"
    runner.kill()
    runner.wait()
    time.sleep(2.5)
    refused = cli(tmp_path, "acquire", "pixel", "--holder", "next", "--purpose", "t")
    assert refused.returncode == 1, "the job still drives the device, past its ttl, after its runner died"
    os.kill(job, signal.SIGKILL)
    for _ in range(100):
        try:
            os.waitpid(job, os.WNOHANG)
        except ChildProcessError:
            pass
        if cli(tmp_path, "acquire", "pixel", "--holder", "next", "--purpose", "t").returncode == 0:
            break
        time.sleep(0.05)
    assert holder(tmp_path, "pixel") == "next"


def test_an_interrupted_run_stops_its_whole_command(tmp_path: Path) -> None:
    env = {**os.environ, "LEASE_DIR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    marker = tmp_path / "grandchild.pid"
    runner = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "lease",
            "run",
            "pixel",
            "--holder",
            "w",
            "--purpose",
            "t",
            "--",
            "sh",
            "-c",
            f"sleep 30 & echo $! > {marker}; wait",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(100):
        if marker.exists() and marker.read_text().strip():
            break
        time.sleep(0.05)
    grandchild = int(marker.read_text())
    runner.send_signal(signal.SIGINT)
    _, err = runner.communicate(timeout=15)
    assert runner.returncode == 130
    assert "Traceback" not in err
    for _ in range(100):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the command's own child outlived the interrupted run")
    assert holder(tmp_path, "pixel") is None


def test_a_waiter_gets_the_device_when_it_is_released(tmp_path: Path) -> None:
    assert cli(tmp_path, "acquire", "pixel", "--holder", "a", "--purpose", "t").returncode == 0
    env = {**os.environ, "LEASE_DIR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    waiter = subprocess.Popen(
        [sys.executable, "-m", "lease", "acquire", "pixel", "--holder", "b", "--purpose", "t", "--wait", "20"], env=env
    )
    time.sleep(1)
    assert waiter.poll() is None
    assert cli(tmp_path, "release", "pixel", "--holder", "a").returncode == 0
    assert waiter.wait(timeout=15) == 0
    assert holder(tmp_path, "pixel") == "b"


def test_simultaneous_acquires_in_one_instant_get_exactly_one_lease(tmp_path: Path) -> None:
    from lease.store import Refused, Store

    for round_ in range(30):
        store = Store(tmp_path / str(round_))
        barrier = threading.Barrier(8)
        wins: list[str] = []

        def race(name: str, store: Store = store, barrier: threading.Barrier = barrier, wins: list[str] = wins) -> None:
            barrier.wait()
            try:
                store.acquire("pixel", name, "race", 60, 0)
            except Refused:
                return
            wins.append(name)

        racers = [threading.Thread(target=race, args=(f"h{i}",)) for i in range(8)]
        for r in racers:
            r.start()
        for r in racers:
            r.join()
        assert len(wins) == 1, f"round {round_}: {wins}"


@pytest.mark.parametrize("action", ["run", "renew", "release", "acquire"])
def test_names_that_are_not_shared_devices_are_refused_by_every_action(action: str, tmp_path: Path) -> None:
    extra = ["--purpose", "t"] if action in ("run", "acquire") else []
    tail = ["--", "true"] if action == "run" else []
    for name in ("compute", "gpu", "Chrome", ""):
        done = cli(tmp_path, action, name, "--holder", "w", *extra, *tail)
        assert done.returncode == 2, (name, done.stdout)
    assert not list(tmp_path.glob("*.json"))


def test_a_zombie_process_is_not_alive() -> None:
    child = subprocess.Popen(["true"])
    for _ in range(100):
        if zombie(child.pid):
            break
        time.sleep(0.02)
    assert not alive(child.pid)
    child.wait()
