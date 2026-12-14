"""Each line must FAIL type checking (test_typefail runs pyright on it and expects one error per call)."""

from __future__ import annotations

from safe_async import Runner


def to_str(x: int) -> str:
    return str(x)


async def afetch(url: str) -> bytes:
    return b""


async def bad(r: Runner) -> int:
    await r.run(to_str, "not-an-int")
    await r.run(afetch, 123)
    await r.run(afetch, "u", missing_kw=1)
    await r.map(to_str, ["a"])
    return await r.run(to_str, 1)
