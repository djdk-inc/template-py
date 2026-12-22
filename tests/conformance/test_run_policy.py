import tomllib
from pathlib import Path

from scripts import permits

ROOT = Path(__file__).resolve().parent.parent.parent


def test_every_command_the_run_policy_calls_denied_is_denied_by_the_settings() -> None:
    denied = tomllib.loads((ROOT / "run-policy.toml").read_text(encoding="utf-8"))["denied"]
    rules = permits.load_rules(ROOT / ".claude" / "settings.json")
    assert denied
    assert [row for row in denied if permits.verdict(rules, "Bash", row["command"], "manual") != permits.DENY] == []
