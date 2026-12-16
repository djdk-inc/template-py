"""The launchd agent that runs a repo's queue, and its state dir."""

from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path
from typing import Any

from landq.runner import Result, Runner

PREFIX = "inc.djdk.landq"
PATH_DIRS = (
    ".local/bin",
    "/opt/homebrew/bin",
    "/opt/homebrew/share/google-cloud-sdk/bin",
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
)


def label(name: str) -> str:
    return f"{PREFIX}.{name}"


def state_dir(name: str, home: Path) -> Path:
    return home / ".local" / "state" / "landq" / name


def plist_path(name: str, home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{label(name)}.plist"


def build_plist(name: str, repo: Path, home: Path) -> dict[str, Any]:
    state = state_dir(name, home)
    path = ":".join(entry if entry.startswith("/") else str(home / entry) for entry in PATH_DIRS)
    return {
        "Label": label(name),
        "ProgramArguments": [sys.executable, "-m", "landq", "run", str(repo)],
        "EnvironmentVariables": {"PATH": path, "UV_CACHE_DIR": str(home / ".cache" / "uv")},
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 60,
        "StandardOutPath": str(state / "launchd.log"),
        "StandardErrorPath": str(state / "launchd.log"),
    }


def domain() -> str:
    return f"gui/{os.getuid()}"


def install(runner: Runner, name: str, repo: Path, queue: Path, home: Path) -> Result:
    state = state_dir(name, home)
    state.mkdir(parents=True, exist_ok=True)
    (state / "queue").write_text(queue.read_text())
    target = plist_path(name, home)
    target.parent.mkdir(parents=True, exist_ok=True)
    runner.run(["launchctl", "bootout", f"{domain()}/{label(name)}"])
    target.write_bytes(plistlib.dumps(build_plist(name, repo, home)))
    return runner.run(["launchctl", "bootstrap", domain(), str(target)])


def unload(runner: Runner, name: str, home: Path) -> None:
    plist_path(name, home).unlink(missing_ok=True)
    runner.run(["launchctl", "bootout", f"{domain()}/{label(name)}"])


def loaded(runner: Runner, name: str) -> bool:
    return runner.run(["launchctl", "print", f"{domain()}/{label(name)}"]).code == 0
