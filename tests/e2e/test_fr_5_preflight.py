import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FR = "FR-5"
KEYS = {"repos", "deps", "tools", "secret", "gcloud", "identity", "needs"}


def test_fr_5_preflight_toml_holds_only_known_keys() -> None:
    config = tomllib.loads((ROOT / "preflight.toml").read_text(encoding="utf-8"))
    assert set(config) <= KEYS
    assert "djdk-inc/template-py" not in config.get("repos", [])
