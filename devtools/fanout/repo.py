"""Git reads for fanout: main's PRODUCT.md and budgets.toml, the live work/fr-* branches, the current branch.

The queue is main as the remote holds it (`<remote>/main`, else local `main`): what fanout reads there is what
landed, never a work tree's uncommitted edits. Reads use the local refs; `fanout` fetches first, hooks do not.
"""

from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from fanout.plan import Plan, select
from fanout.product import FR, parse

PRODUCT = "PRODUCT.md"
BUDGETS = "budgets.toml"


class Failed(Exception):
    pass


def git(args: list[str], cwd: Path, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise Failed(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip() if result.returncode == 0 else ""


@dataclass(frozen=True)
class Repo:
    root: Path  # the main checkout: worktrees go beside it, in <root>-worktrees/
    common: Path  # the git common dir: fanout's records go in <common>/fanout/
    remote: str
    main: str  # the ref the queue is read from

    @classmethod
    def find(cls, cwd: Path, remote: str = "origin") -> Repo | None:
        raw = git(["rev-parse", "--git-common-dir"], cwd, check=False)
        if not raw:
            return None
        common = Path(raw) if Path(raw).is_absolute() else (cwd / raw)
        common = common.resolve()
        remotes = git(["remote"], cwd, check=False).splitlines()
        head = git(["symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD"], cwd, check=False)
        name = head.rsplit("/", 1)[-1] if head else "main"
        main = f"refs/remotes/{remote}/{name}" if remote in remotes else f"refs/heads/{name}"
        return cls(common.parent, common, remote if remote in remotes else "", main)

    def fetch(self) -> None:
        if self.remote:
            git(["fetch", "--prune", "--quiet", self.remote], self.root)

    def base(self) -> str:
        sha = git(["rev-parse", "--verify", "--quiet", f"{self.main}^{{commit}}"], self.root, check=False)
        if not sha:
            raise Failed(f"{self.main} does not exist")
        return sha

    def show(self, path: str) -> str | None:
        result = subprocess.run(
            ["git", "show", f"{self.main}:{path}"], cwd=self.root, capture_output=True, text=True, check=False
        )
        return result.stdout if result.returncode == 0 else None

    def frs(self) -> list[FR]:
        text = self.show(PRODUCT)
        return parse(text) if text is not None else []

    def cap(self) -> int | None:
        text = self.show(BUDGETS)
        if text is None:
            return None
        try:
            table = tomllib.loads(text).get("fanout")
        except tomllib.TOMLDecodeError:
            return None
        sessions = cast(dict[str, Any], table).get("sessions") if isinstance(table, dict) else None
        return sessions if isinstance(sessions, int) and not isinstance(sessions, bool) and sessions >= 0 else None

    def work_branches(self) -> list[str]:
        refs = ["refs/heads/work/"] + ([f"refs/remotes/{self.remote}/work/"] if self.remote else [])
        names = git(["for-each-ref", "--format=%(refname)", *refs], self.root, check=False).splitlines()
        prefix = f"refs/remotes/{self.remote}/"
        return [n.removeprefix("refs/heads/").removeprefix(prefix) for n in names if n]

    def plan(self) -> Plan:
        return select(self.frs(), self.work_branches(), self.cap())


def current_branch(cwd: Path) -> str:
    return git(["branch", "--show-current"], cwd, check=False)
