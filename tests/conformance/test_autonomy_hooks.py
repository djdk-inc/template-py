import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "hooks" / "dev_tools.py"
SKIPPED = "dev tools skipped:"
DEV_TOOLS = ("install", "hook ask", "hook stop")


def commands(event: str, matcher: str | None = None) -> list[str]:
    settings = cast(dict[str, Any], json.loads((ROOT / ".claude" / "settings.json").read_text()))
    groups = cast(list[dict[str, Any]], settings["hooks"].get(event, []))
    return [
        str(h["command"])
        for g in groups
        if matcher is None or g.get("matcher") == matcher
        for h in cast(list[dict[str, Any]], g["hooks"])
    ]


def dev_tool_command(args: str) -> str:
    every = commands("SessionStart") + commands("PreToolUse", "AskUserQuestion") + commands("Stop")
    found = [c for c in every if c.startswith("s=scripts/hooks/dev_tools.py;") and c.endswith(f'"$s" {args}')]
    assert len(found) == 1, f"no single hook runs dev_tools.py {args}"
    return found[0]


def bin_dir(tmp_path: Path, stubs: dict[str, str]) -> Path:
    path = tmp_path / "bin"
    path.mkdir()
    uv = shutil.which("uv")
    assert uv, "uv is not on PATH"
    (path / "uv").symlink_to(uv)
    for name, body in stubs.items():
        stub = path / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    return path


def env(path: Path, opt_in: bool) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k != "TEMPLATE_DEV_TOOLS"}
    base |= {"PATH": f"{path}:/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(ROOT)}
    return base | ({"TEMPLATE_DEV_TOOLS": "1"} if opt_in else {})


def test_every_autonomy_and_land_hook_goes_through_dev_tools() -> None:
    joined = "\n".join(commands("SessionStart") + commands("PreToolUse") + commands("Stop"))
    assert not re.search(r"(^|&&\s*)(autonomy|land|uv tool install)\b", joined, re.MULTILINE)
    for args in DEV_TOOLS:
        dev_tool_command(args)
    assert re.search(r'DEVELOPMENT = "git\+https://\S+@[0-9a-f]{40}"', SCRIPT.read_text())


def test_each_hook_skips_with_exit_0_when_the_tools_are_missing(tmp_path: Path) -> None:
    path = bin_dir(tmp_path, {})
    for args in DEV_TOOLS:
        result = subprocess.run(
            ["/bin/bash", "-c", dev_tool_command(args)],
            input="{}",
            env=env(path, opt_in=False),
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (args, result.stderr)
        assert SKIPPED in result.stdout, (args, result.stdout)


def test_install_is_opt_in_pinned_and_a_failed_install_skips(tmp_path: Path) -> None:
    record = tmp_path / "uv-args"
    path = bin_dir(tmp_path, {})
    (path / "uv").unlink()
    (path / "uv").write_text(f'#!/bin/sh\necho "$@" > {record}\nexit 1\n')
    (path / "uv").chmod(0o755)
    run = [sys.executable, str(SCRIPT), "install"]
    off = subprocess.run(run, env=env(path, opt_in=False), capture_output=True, text=True, check=False)
    assert (off.returncode, record.exists()) == (0, False)
    assert "TEMPLATE_DEV_TOOLS=1" in off.stdout
    on = subprocess.run(run, env=env(path, opt_in=True), capture_output=True, text=True, check=False)
    assert on.returncode == 0
    assert SKIPPED in on.stdout
    assert re.fullmatch(r"tool install --quiet git\+https://\S+@[0-9a-f]{40}\n", record.read_text())


def test_an_installed_autonomy_gets_the_event_and_its_answer_passes_through(tmp_path: Path) -> None:
    reply = 'cat >/dev/null\necho "{\\"decision\\": \\"block\\", \\"event\\": \\"$2\\"}"\nexit 3'
    path = bin_dir(tmp_path, {"autonomy": reply})
    for event in ("stop", "ask"):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "hook", event],
            input="{}",
            env=env(path, opt_in=False),
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 3
        assert json.loads(result.stdout) == {"decision": "block", "event": event}
