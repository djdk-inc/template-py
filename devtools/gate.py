import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
UV = ("uv", "run", "--locked")
DIRECTIVES = Path(os.environ.get("DEVTOOLS_DIRECTIVES", HERE.parents[1] / "development"))
CONCURRENT: dict[str, tuple[str, ...]] = {
    "lock": ("uv", "lock", "--check"),
    "ruff": (*UV, "ruff", "check"),
    "format": (*UV, "ruff", "format", "--check"),
    "pyright": (*UV, "pyright"),
    "pytest": (*UV, "pytest", "-n", "auto", "-p", "no:cacheprovider"),
    "paved": (*UV, "paved"),
    "policy": (*UV, "policy"),
    "frlint": (*UV, "frlint", "--check"),
}


def enforcement() -> tuple[str, ...] | None:
    if not (DIRECTIVES / "directives" / "enforcement.toml").is_file():
        return None
    return (*UV, "python", "-m", "enforcement", "--root", str(DIRECTIVES), "--workspace", str(DIRECTIVES.parent))


def main() -> int:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if subprocess.run(("uv", "sync", "--locked", "--quiet"), cwd=HERE, env=env, check=False).returncode:
        return 1
    steps: dict[str, tuple[str, ...]] = dict(CONCURRENT)
    if (registry := enforcement()) is None:
        sys.stdout.write(f"skipped: enforcement (no development checkout at {DIRECTIVES})\n")
    else:
        steps["enforcement"] = registry
    running = {
        name: subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for name, cmd in steps.items()
    }
    red = 0
    for name, process in running.items():
        output, _ = process.communicate()
        if process.returncode:
            red = 1
            sys.stdout.write(f"--- {name}: RED\n{output}")
        else:
            sys.stdout.write(f"--- {name}: green\n")
    return red


if __name__ == "__main__":
    sys.exit(main())
