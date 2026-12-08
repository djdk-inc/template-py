import json
import subprocess
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent.parent.parent
UV = ["uv", "run", "--frozen", "--quiet"]
STRUCTURAL = {".py", ".yml", ".yaml", ".sh"}
BASH_SCRIPTS = {ROOT / "scripts" / "pre-push", ROOT / "scripts" / "gate"}


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*UV, *args], cwd=ROOT, capture_output=True, text=True, check=False)


def failed(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [(result.stdout + result.stderr).strip()] if result.returncode != 0 else []


def problems(path: Path) -> list[str]:
    target = str(path)
    found: list[str] = []
    if path.suffix == ".py":
        run(["ruff", "check", "--fix", "--quiet", target])
        run(["ruff", "format", "--quiet", target])
        found += failed(run(["ruff", "check", "--quiet", target]))
    if path.suffix in STRUCTURAL or path in BASH_SCRIPTS:
        found += failed(run(["ast-grep", "scan", target]))
    if path.suffix == ".toml":
        found += failed(run(["python", "scripts/check.py", target]))
    return found


def main() -> int:
    event = cast(dict[str, object], json.loads(sys.stdin.read() or "{}"))
    raw_input = event.get("tool_input")
    tool_input: dict[str, object] = cast(dict[str, object], raw_input) if isinstance(raw_input, dict) else {}
    file_path = tool_input.get("file_path")
    if not file_path:
        return 0
    path = Path(str(file_path)).resolve()
    if not path.is_file() or not path.is_relative_to(ROOT):
        return 0
    found = problems(path)
    if not found:
        return 0
    reason = f"after-edit: {path.relative_to(ROOT)} breaks a rule that runs at commit; fix it now:\n" + "\n".join(found)
    sys.stdout.write(json.dumps({"decision": "block", "reason": reason}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
