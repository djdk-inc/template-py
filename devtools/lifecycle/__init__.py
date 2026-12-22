"""lifecycle: grade an FR run's session setup, merge, cleanup, push and approval-prompt stages (FR28-30, 32, 35).

`lifecycle fr29` runs that stage's Inspect AI eval on the checkout you stand in. Each eval reads its inputs from the
FR<n>_* environment variables, or from FR_RUN_TRANSCRIPT, FR_REPO and FR_BRANCH.
"""

import os
import subprocess
import sys
from pathlib import Path

from frsetup import inspect_run
from toolversion import banner

HERE = Path(__file__).resolve().parent
STAGES = tuple(sorted(path.stem for path in HERE.glob("fr[0-9]*.py")))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--version"]:
        sys.stdout.write(banner("lifecycle") + "\n")
        return 0
    if len(args) != 1 or args[0] not in STAGES:
        sys.stderr.write(f"usage: lifecycle {'|'.join(STAGES)}\n")
        return 2
    cwd = str(Path.cwd())
    env = {"FR28_REPO_DIR": cwd, "FR30_CHECKOUT": cwd, "FR32_CHECKOUT": cwd, **os.environ}
    logs = Path(cwd) / "work" / "lifecycle"
    return subprocess.run(inspect_run(str(HERE / f"{args[0]}.py"), str(logs)), env=env, check=False).returncode
