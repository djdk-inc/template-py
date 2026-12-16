"""landq's per-repo settings: `[tool.landq]` in the target repo's pyproject.toml."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

DEFAULT_SYNC = "uv sync --frozen"
KEYS = {"skip_live", "sync", "device"}
DEVICE_KEYS = {"name", "ready", "hint"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Device:
    name: str
    ready: str
    hint: str


@dataclass(frozen=True)
class Config:
    skip_live: re.Pattern[str] | None
    sync: str
    device: Device | None


def text(table: dict[str, Any], key: str, default: str | None = None) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"[tool.landq] {key} must be a non-empty string")
    return value


def parse(data: dict[str, Any]) -> Config:
    unknown = sorted(data.keys() - KEYS)
    if unknown:
        raise ConfigError(f"[tool.landq] unknown keys: {', '.join(unknown)}")
    pattern: re.Pattern[str] | None = None
    if "skip_live" in data:
        try:
            pattern = re.compile(text(data, "skip_live"))
        except re.error as error:
            raise ConfigError(f"[tool.landq] skip_live is not a regex: {error}") from error
    device: Device | None = None
    if "device" in data:
        table = data["device"]
        if not isinstance(table, dict):
            raise ConfigError("[tool.landq.device] must be a table")
        raw = cast(dict[str, Any], table)
        unknown = sorted(raw.keys() - DEVICE_KEYS)
        if unknown:
            raise ConfigError(f"[tool.landq.device] unknown keys: {', '.join(unknown)}")
        hint = raw.get("hint", "")
        device = Device(text(raw, "name"), text(raw, "ready"), hint if isinstance(hint, str) else "")
    return Config(pattern, text(data, "sync", DEFAULT_SYNC), device)


def load(repo: Path) -> Config:
    path = repo / "pyproject.toml"
    if not path.is_file():
        raise ConfigError(f"{path} does not exist")
    tool = cast(dict[str, Any], tomllib.loads(path.read_text()).get("tool", {}))
    return parse(cast(dict[str, Any], tool.get("landq", {})))
