"""autonomy's case set (autonomy/cases.toml): each hook event through autonomy.hooks.run, as the hook runs it."""

from __future__ import annotations

import io
import json
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from autonomy import hooks

CASES = cast(
    list[dict[str, Any]],
    tomllib.loads((Path(__file__).resolve().parents[1] / "cases.toml").read_text())["case"],
)


@pytest.mark.parametrize("case", CASES, ids=[str(c["name"]) for c in CASES])
def test_case(case: dict[str, Any]) -> None:
    given = cast(dict[str, Any], case["input"])
    out = io.StringIO()
    assert hooks.run(str(given["event"]), json.dumps(given["payload"]), out) == 0
    said = out.getvalue()
    if case["expect"] == "pass":
        assert said == ""
        return
    decision = cast(dict[str, Any], json.loads(said))
    specific = cast(dict[str, Any], decision.get("hookSpecificOutput", {}))
    denied = decision.get("decision") == "block" or specific.get("permissionDecision") == "deny"
    assert denied and case["reason"] in said, said
