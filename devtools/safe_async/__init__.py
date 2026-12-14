"""safe_async: run arbitrary callables (sync or async) with typed, bounded, structured concurrency.

Quick start::

    async with Runner(max_concurrency=8, timeout=5.0) as r:
        body = await r.run(fetch, url)                    # async fn -> event loop
        digest = await r.run(hashlib.sha256, data)        # sync fn  -> thread pool
        sizes = await r.map(len, ["a", "bb"])             # fail-fast, ordered
        results = await r.try_map(parse, rows)            # never raises: list[Result[T]]

    # CPU-bound parallelism (fn + args must be picklable):
    async with Runner(mode="process") as r:
        primes = await r.map(count_primes, [10**6] * 8)

Execution routing (``mode``):
    "auto"    async fn -> awaited on the loop; sync fn -> thread pool.  (default)
    "thread"  everything sync runs in the thread pool.
    "process" sync fn runs in a process pool (true parallelism, bypasses the GIL).

Safety guarantees:
    * Concurrency is capped by a semaphore (``max_concurrency``).
    * ``map`` uses ``asyncio.TaskGroup``: first failure cancels siblings, errors surface as ExceptionGroup.
    * ``try_*`` variants capture ``Exception`` into ``Err`` but let cancellation/KeyboardInterrupt propagate.
    * Pools are created on ``__aenter__`` and shut down on ``__aexit__``; use outside the context is an error.

Caveat: a timeout cancels the *await*; a thread/process already running cannot be killed and finishes
in the background. Pool shutdown on exit waits for it.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import os
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Generic, Literal, NoReturn, ParamSpec, TypeAlias, TypeVar, cast, final, overload

__all__ = ["Err", "Mode", "Ok", "Result", "Runner", "RunnerClosedError"]

P = ParamSpec("P")
T = TypeVar("T")
A = TypeVar("A")

Mode: TypeAlias = Literal["auto", "thread", "process"]


# --------------------------------------------------------------------------- Result


@final
@dataclass(frozen=True, slots=True)
class Ok(Generic[T]):
    value: T

    def is_ok(self) -> Literal[True]:
        return True

    def unwrap(self) -> T:
        return self.value


@final
@dataclass(frozen=True, slots=True)
class Err:
    error: Exception

    def is_ok(self) -> Literal[False]:
        return False

    def unwrap(self) -> NoReturn:
        raise self.error


Result: TypeAlias = Ok[T] | Err
"""Pattern-match it: ``match res: case Ok(v): ... case Err(e): ...``"""


class RunnerClosedError(RuntimeError):
    """Runner used outside its ``async with`` block."""


# --------------------------------------------------------------------------- Runner


@final
class Runner:
    def __init__(
        self,
        *,
        max_concurrency: int = 16,
        timeout: float | None = None,
        mode: Mode = "auto",
        max_workers: int | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if timeout is not None and timeout <= 0:
            raise ValueError("timeout must be > 0 or None")
        if mode not in ("auto", "thread", "process"):
            raise ValueError(f"unknown mode: {mode!r}")
        self._max_concurrency = max_concurrency
        self._timeout = timeout
        self._mode: Mode = mode
        self._max_workers = max_workers or min(max_concurrency, (os.cpu_count() or 1) * (1 if mode == "process" else 4))
        self._sem: asyncio.Semaphore | None = None
        self._pool: Executor | None = None

    # ---- lifecycle

    async def __aenter__(self) -> Runner:
        if self._sem is not None:
            raise RuntimeError("Runner is not re-entrant")
        self._sem = asyncio.Semaphore(self._max_concurrency)
        self._pool = (
            ProcessPoolExecutor(max_workers=self._max_workers)
            if self._mode == "process"
            else ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="safe_async")
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        pool, self._pool, self._sem = self._pool, None, None
        if pool is not None:
            # Cancel queued work; wait for running work off the loop so we don't block it.
            await asyncio.to_thread(pool.shutdown, wait=True, cancel_futures=True)

    # ---- single call

    @overload
    async def run(self, fn: Callable[P, Awaitable[T]], /, *args: P.args, **kwargs: P.kwargs) -> T: ...
    @overload
    async def run(self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T: ...
    async def run(self, fn: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs) -> Any:
        """Run ``fn(*args, **kwargs)`` under the concurrency cap and timeout. Raises on failure."""
        sem = self._require_open()[0]
        async with sem:
            async with asyncio.timeout(self._timeout):
                return await self._dispatch(fn, args, kwargs)

    @overload
    async def try_run(self, fn: Callable[P, Awaitable[T]], /, *args: P.args, **kwargs: P.kwargs) -> Result[T]: ...
    @overload
    async def try_run(self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> Result[T]: ...
    async def try_run(self, fn: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs) -> Any:
        """Like ``run`` but returns ``Ok``/``Err`` instead of raising (cancellation still propagates)."""
        try:
            return Ok(await self.run(fn, *args, **kwargs))
        except Exception as e:  # noqa: BLE001 - capturing is the point
            return Err(e)

    # ---- fan-out

    @overload
    async def map(self, fn: Callable[[A], Awaitable[T]], items: Iterable[A], /) -> list[T]: ...
    @overload
    async def map(self, fn: Callable[[A], T], items: Iterable[A], /) -> list[T]: ...
    async def map(self, fn: Callable[[A], object], items: Iterable[A], /) -> Any:
        """Apply ``fn`` to every item concurrently; results keep input order.

        Fail-fast: the first exception cancels remaining tasks and is raised inside an ExceptionGroup.
        """
        self._require_open()
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(self.run(fn, item)) for item in items]
        return [t.result() for t in tasks]

    @overload
    async def try_map(self, fn: Callable[[A], Awaitable[T]], items: Iterable[A], /) -> list[Result[T]]: ...
    @overload
    async def try_map(self, fn: Callable[[A], T], items: Iterable[A], /) -> list[Result[T]]: ...
    async def try_map(self, fn: Callable[[A], object], items: Iterable[A], /) -> Any:
        """Apply ``fn`` to every item concurrently; never raises for item failures. Input order kept."""
        self._require_open()
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(self.try_run(fn, item)) for item in items]
        return [t.result() for t in tasks]

    # ---- internals

    def _require_open(self) -> tuple[asyncio.Semaphore, Executor]:
        if self._sem is None or self._pool is None:
            raise RunnerClosedError("use Runner inside `async with Runner(...) as r:`")
        return self._sem, self._pool

    async def _dispatch(self, fn: Callable[..., object], args: tuple[object, ...], kwargs: dict[str, object]) -> object:
        pool = self._require_open()[1]
        if inspect.iscoroutinefunction(fn):
            if self._mode == "process":
                raise TypeError("mode='process' runs sync callables only; got a coroutine function")
            return await cast(Callable[..., Awaitable[object]], fn)(*args, **kwargs)

        loop = asyncio.get_running_loop()
        call = functools.partial(fn, *args, **kwargs)
        if self._mode != "process":
            # Propagate contextvars into the worker thread (as asyncio.to_thread does).
            call = functools.partial(contextvars.copy_context().run, call)
        result = await loop.run_in_executor(pool, call)
        # A sync wrapper (lambda, decorator) may hand back an awaitable; finish it on the loop.
        if inspect.isawaitable(result):
            return await result
        return result
