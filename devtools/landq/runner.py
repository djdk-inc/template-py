"""The one seam every external call goes through (git, gh, land, launchctl, osascript, shell commands, sleeping), so
tests swap in fakes."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Result:
    code: int
    out: str


class Runner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        log: Path | None = None,
    ) -> Result: ...

    def sleep(self, seconds: float) -> None: ...


class SubprocessRunner:
    def run(
        self,
        argv: Sequence[str],
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        log: Path | None = None,
    ) -> Result:
        merged = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        merged.update(env or {})
        try:
            done = subprocess.run(
                list(argv),
                cwd=cwd,
                env=merged,
                input=stdin,
                stdin=None if stdin is not None else subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
            )
            result = Result(done.returncode, done.stdout + done.stderr)
        except OSError as error:
            result = Result(127, f"{argv[0]}: {error}\n")
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(result.out)
        return result

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def shell(command: str) -> list[str]:
    return ["sh", "-c", command]
