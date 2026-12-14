import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SUFFIXES = {".py", ".toml", ".json", ".yml", ".yaml"}
BASH_SCRIPTS = {"scripts/pre-push", "scripts/gate"}
UNLOCKED = re.compile(r"""\buv\b["',\s]+run\b(?!["',\s]+--locked\b)""")


def tracked() -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    paths = [path for path in listed.splitlines() if not path.startswith("devtools/")]
    return [path for path in paths if Path(path).suffix in SUFFIXES or path in BASH_SCRIPTS]


def unlocked(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if UNLOCKED.search(line)]


def test_every_uv_run_is_locked() -> None:
    found = {
        path: hits
        for path in tracked()
        if (ROOT / path).is_file() and (hits := unlocked((ROOT / path).read_text(encoding="utf-8")))
    }
    assert found == {}, f"uv calls missing the lock check: {found}"


def test_the_check_sees_both_command_forms() -> None:
    uv = "uv"
    run = "run"
    assert unlocked(f"{uv} {run} python x.py")
    assert unlocked(f'["{uv}", "{run}", "--quiet", "python"]')
    assert not unlocked(f'("{uv}", "{run}", "--locked")')
    assert unlocked(f'("{uv}", "{run}", "--frozen")')
    assert not unlocked(f"{uv} {run} --locked --quiet python x.py")
