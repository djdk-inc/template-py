import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SUFFIXES = {".py", ".toml", ".json", ".yml", ".yaml"}
BASH_SCRIPTS = {"scripts/pre-push", "scripts/gate"}
UNFROZEN = re.compile(r"""\buv\b["',\s]+run\b(?!["',\s]+--frozen\b)""")


def tracked() -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [path for path in listed.splitlines() if Path(path).suffix in SUFFIXES or path in BASH_SCRIPTS]


def unfrozen(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if UNFROZEN.search(line)]


def test_every_uv_run_is_frozen() -> None:
    found = {
        path: hits
        for path in tracked()
        if (ROOT / path).is_file() and (hits := unfrozen((ROOT / path).read_text(encoding="utf-8")))
    }
    assert found == {}, f"unfrozen invocations: {found}"


def test_the_check_sees_both_command_forms() -> None:
    uv = "uv"
    run = "run"
    assert unfrozen(f"{uv} {run} python x.py")
    assert unfrozen(f'["{uv}", "{run}", "--quiet", "python"]')
    assert not unfrozen(f'("{uv}", "{run}", "--frozen")')
    assert not unfrozen(f"{uv} {run} --frozen --quiet python x.py")
