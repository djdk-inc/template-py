from __future__ import annotations

import asyncio
import contextvars
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, TypeVar

import pytest

from safe_async import Err, Ok, Runner, RunnerClosedError

T = TypeVar("T")


def go(fn: Callable[[], Coroutine[Any, Any, T]]) -> T:
    return asyncio.run(fn())


# ---- module-level fns (picklable for process mode)


def square(x: int) -> int:
    return x * x


def boom(x: int) -> int:
    raise ValueError(f"bad {x}")


def busy(n: int) -> int:
    return sum(i * i for i in range(n))


async def asquare(x: int) -> int:
    await asyncio.sleep(0)
    return x * x


# ---- tests


def test_sync_runs_in_thread_async_on_loop() -> None:
    async def main() -> None:
        main_thread = threading.get_ident()
        async with Runner() as r:
            assert await r.run(threading.get_ident) != main_thread
            assert await r.run(asquare, 4) == 16
            assert await r.run(square, 5) == 25

    go(main)


def test_kwargs_and_lambda_returning_coroutine() -> None:
    async def main() -> None:
        async with Runner() as r:
            assert await r.run(int, "ff", base=16) == 255
            assert await r.run(lambda: asquare(3)) == 9

    go(main)


def test_concurrency_cap_enforced() -> None:
    active = peak = 0

    async def track(_: int) -> None:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1

    async def main() -> None:
        async with Runner(max_concurrency=3) as r:
            await r.map(track, range(20))

    go(main)
    assert peak == 3


def test_map_preserves_order() -> None:
    async def jitter(i: int) -> int:
        await asyncio.sleep((10 - i) * 0.001)
        return i

    async def main() -> list[int]:
        async with Runner() as r:
            return await r.map(jitter, range(10))

    assert go(main) == list(range(10))


def test_map_fail_fast_cancels_siblings() -> None:
    finished: list[int] = []

    async def work(i: int) -> int:
        if i == 0:
            raise ValueError("first")
        await asyncio.sleep(1)
        finished.append(i)
        return i

    async def main() -> None:
        async with Runner() as r:
            await r.map(work, range(5))

    with pytest.raises(ExceptionGroup) as ei:
        go(main)
    assert [str(e) for e in ei.value.exceptions] == ["first"]
    assert finished == []


def test_try_map_collects_results() -> None:
    def maybe(x: int) -> int:
        return boom(x) if x % 2 else x

    async def main() -> None:
        async with Runner() as r:
            res = await r.try_map(maybe, range(4))
        assert [type(x) for x in res] == [Ok, Err, Ok, Err]
        match res[1]:
            case Err(error=e):
                assert isinstance(e, ValueError)
            case Ok():
                pytest.fail("expected Err")
        assert res[2].unwrap() == 2
        with pytest.raises(ValueError):
            res[3].unwrap()

    go(main)


def test_timeout() -> None:
    async def main() -> None:
        async with Runner(timeout=0.05) as r:
            with pytest.raises(TimeoutError):
                await r.run(asyncio.sleep, 1)
            res = await r.try_run(time.sleep, 0.2)  # sync: await cancelled, thread finishes on exit
            assert isinstance(res, Err) and isinstance(res.error, TimeoutError)

    go(main)


def test_try_run_does_not_swallow_cancellation() -> None:
    async def main() -> None:
        async with Runner() as r:
            t = asyncio.create_task(r.try_run(asyncio.sleep, 10))
            await asyncio.sleep(0.01)
            t.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t

    go(main)


def test_contextvars_reach_threads() -> None:
    var: contextvars.ContextVar[str] = contextvars.ContextVar("var", default="unset")

    async def main() -> str:
        var.set("request-42")
        async with Runner() as r:
            return await r.run(var.get)

    assert go(main) == "request-42"


def _process_pools_allowed() -> bool:
    try:
        multiprocessing.Lock()
        os.sysconf("SC_SEM_NSEMS_MAX")
    except PermissionError:
        return False
    return True


needs_process_pool = pytest.mark.skipif(
    not _process_pools_allowed(),
    reason="process pools read semaphore limits, which the Claude Code sandbox denies",
)


@needs_process_pool
def test_process_mode_parallel() -> None:
    async def main() -> list[int]:
        async with Runner(mode="process", max_concurrency=4) as r:
            return await r.map(busy, [200_000] * 4)

    assert go(main) == [busy(200_000)] * 4


@needs_process_pool
def test_process_mode_rejects_coroutine_fn() -> None:
    async def main() -> None:
        async with Runner(mode="process") as r:
            await r.run(asquare, 2)

    with pytest.raises(TypeError, match="sync callables only"):
        go(main)


def test_closed_runner_and_bad_config() -> None:
    async def main() -> None:
        r = Runner()
        with pytest.raises(RunnerClosedError):
            await r.run(square, 1)
        async with r:
            pass
        with pytest.raises(RunnerClosedError):
            await r.run(square, 1)

    go(main)
    with pytest.raises(ValueError):
        Runner(max_concurrency=0)
    with pytest.raises(ValueError):
        Runner(timeout=0)


def test_typefail_lines_each_fail_type_checking(tmp_path: Path) -> None:
    typefail = tmp_path / "typefail.py"
    shutil.copy(Path(__file__).with_name("typefail.py"), typefail)
    done = subprocess.run(
        [sys.executable, "-m", "pyright", "--outputjson", str(typefail)],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    report = json.loads(done.stdout[done.stdout.index("{") :])
    lines = {d["range"]["start"]["line"] for d in report["generalDiagnostics"] if d["severity"] == "error"}
    calls = [i for i, line in enumerate(typefail.read_text().splitlines()) if "await r." in line]
    assert calls
    assert set(calls) <= lines, (calls, lines)
