"""Static type assertions; checked by pyright strict in the gate, never executed."""

from __future__ import annotations

from typing import assert_type

from safe_async import Ok, Result, Runner


def to_str(x: int) -> str:
    return str(x)


async def afetch(url: str, *, retries: int = 0) -> bytes:
    return b""


async def check(r: Runner) -> None:
    assert_type(await r.run(to_str, 1), str)
    assert_type(await r.run(afetch, "u", retries=2), bytes)  # coroutine unwrapped to bytes
    assert_type(await r.map(to_str, [1, 2]), list[str])
    assert_type(await r.map(afetch, ["a"]), list[bytes])
    assert_type(await r.try_run(afetch, "u"), Result[bytes])
    res = await r.try_map(to_str, [1])
    assert_type(res, list[Result[str]])
    if isinstance(res[0], Ok):
        assert_type(res[0].value, str)
