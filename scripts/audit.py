import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEVTOOLS = ROOT / "devtools"


def command() -> tuple[str, ...] | None:
    if (DEVTOOLS / "pyproject.toml").is_file():
        return ("uv", "run", "--locked", "--quiet", "--project", str(DEVTOOLS), "remedy")
    installed = shutil.which("remedy")
    return (installed,) if installed else None


def main() -> None:
    found = command()
    if found is None:
        sys.stdout.write("audit failed: remedy is not installed; run `uv run --locked python scripts/setup.py`\n")
        raise SystemExit(1)
    raise SystemExit(subprocess.run([*found, str(ROOT)], cwd=ROOT, check=False).returncode)


if __name__ == "__main__":
    main()
