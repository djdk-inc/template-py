import json
import tomllib
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
FR = "FR-6"


def test_fr_6_preflight_toml_sets_the_floors_the_gate_needs() -> None:
    tools = tomllib.loads((ROOT / "preflight.toml").read_text(encoding="utf-8"))["tools"]
    assert {"uv", "git", "gh"} <= set(tools)
    assert tuple(int(p) for p in tools["git"].split(".")) >= (2, 45)


def test_fr_6_a_red_preflight_only_reports() -> None:
    settings = cast(dict[str, Any], json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")))
    assert "hooks" not in settings
    assert not (ROOT / "scripts" / "hooks").exists()
