import os
import shutil
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATE: dict[str, Path] = {}
STALE_AFTER_SECONDS = 3600.0


def sweep_stale(base: Path, keep: Path) -> None:
    for candidate in base.iterdir():
        if candidate == keep:
            continue
        try:
            if time.time() - candidate.stat().st_mtime > STALE_AFTER_SECONDS:
                shutil.rmtree(candidate, ignore_errors=True)
        except OSError:
            continue


def pytest_configure(config: pytest.Config) -> None:
    base = ROOT / "work" / "test-tmp"
    base.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=base))
    sweep_stale(base, run_dir)
    STATE["run_dir"] = run_dir
    os.environ["TMPDIR"] = str(run_dir)
    tempfile.tempdir = str(run_dir)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    run_dir = STATE.get("run_dir")
    if run_dir is not None:
        shutil.rmtree(run_dir, ignore_errors=True)
