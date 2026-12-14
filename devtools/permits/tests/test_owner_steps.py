"""permits/OWNER-STEPS.md: every block parses, every step says where it goes and why only David."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

STEPS = Path(__file__).resolve().parents[1] / "OWNER-STEPS.md"
STEP = re.compile(r"^## (\d+)\. (.+?)\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
BLOCK = re.compile(r"^```(\w+)\n(.*?)^```", re.MULTILINE | re.DOTALL)
AUTO_MODE_KEYS = {"environment", "allow", "soft_deny", "hard_deny"}


def steps() -> list[tuple[int, str, str]]:
    return [(int(number), title, body) for number, title, body in STEP.findall(STEPS.read_text())]


def test_steps_are_numbered_in_order_and_each_names_its_place_and_reason() -> None:
    found = steps()
    assert [number for number, _, _ in found] == list(range(1, len(found) + 1))
    missing = [title for _, title, body in found if "Goes in:" not in body or "Why only David:" not in body]
    assert missing == []


def test_every_block_parses() -> None:
    blocks = BLOCK.findall(STEPS.read_text())
    assert {kind for kind, _ in blocks} == {"json", "sh"}
    for kind, text in blocks:
        if kind == "json":
            auto_mode = cast(dict[str, list[str]], cast(dict[str, Any], json.loads(text))["autoMode"])
            assert set(auto_mode) <= AUTO_MODE_KEYS
            assert all(rules[0] == "$defaults" for rules in auto_mode.values())
        else:
            assert subprocess.run(["bash", "-n"], input=text, text=True, check=False).returncode == 0


def test_the_mac_and_cloud_blocks_carry_the_same_rules(tmp_path: Path) -> None:
    blocks = dict(BLOCK.findall(STEPS.read_text()))
    script = (
        blocks["sh"]
        .replace('"$HOME/.claude"', f'"{tmp_path}/.claude"')
        .replace("Path.home()", f"Path({str(tmp_path)!r})")
    )
    subprocess.run(["bash", "-c", script], check=True)
    written = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert written == json.loads(blocks["json"])
