import os
import shutil
import subprocess
import sys

DEVELOPMENT = "git+https://github.com/djdk-inc/development@d88cad5439e9b4c9ddce012b844e715492d903b6"
OPT_IN = "TEMPLATE_DEV_TOOLS"
TOOLS = ("autonomy", "land")
EVENTS = ("stop", "ask")
USAGE = "usage: dev_tools.py install | hook stop | hook ask"


def skip(message: str) -> int:
    sys.stdout.write(f"dev tools skipped: {message}\n")
    return 0


def install() -> int:
    if all(shutil.which(tool) for tool in TOOLS):
        return 0
    if os.environ.get(OPT_IN) != "1":
        return skip(f"autonomy and land are the owner's optional toolchain; set {OPT_IN}=1 to install them")
    uv = shutil.which("uv")
    if uv is None:
        return skip("uv is not on PATH, so autonomy and land were not installed")
    result = subprocess.run(
        [uv, "tool", "install", "--quiet", DEVELOPMENT], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        reason = (result.stderr.strip().splitlines() or ["no output"])[-1]
        return skip(f"installing {DEVELOPMENT} failed ({reason})")
    return 0


def hook(event: str) -> int:
    autonomy = shutil.which("autonomy")
    if autonomy is None:
        return skip(f"autonomy is not installed, so `autonomy hook {event}` did not run")
    return subprocess.run([autonomy, "hook", event], check=False).returncode


def main(args: list[str]) -> int:
    if args == ["install"]:
        return install()
    if len(args) == 2 and args[0] == "hook" and args[1] in EVENTS:
        return hook(args[1])
    raise SystemExit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
