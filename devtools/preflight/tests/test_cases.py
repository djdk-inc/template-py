"""preflight's case set (preflight/cases.toml), each case a session's world as the output of the commands run."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from preflight import Runner, Which, preflight, verdict

CASES = cast(
    list[dict[str, Any]], tomllib.loads((Path(__file__).resolve().parents[1] / "cases.toml").read_text())["case"]
)


def world(case: dict[str, Any]) -> tuple[Runner, Which]:
    spec = cast(dict[str, Any], case["input"])
    answers = cast(dict[str, list[Any]], spec.get("answers", {}))
    missing = set(cast(list[str], spec.get("missing", [])))

    def runner(args: list[str], cwd: Path) -> tuple[int, str]:
        command = " ".join(args)
        if command == "git remote get-url origin":
            return 0, str(spec["origin"])
        if command == "git branch --show-current":
            return 0, "claude/work"
        if command.startswith("git symbolic-ref") and "git symbolic-ref" not in answers:
            return 0, "origin/main"
        for prefix, (code, out) in sorted(answers.items(), key=lambda item: -len(item[0])):
            if command.startswith(prefix):
                return int(code), str(out)
        return (0, "200") if args[0] == "curl" else (0, "")

    def which(name: str) -> str | None:
        return None if name in missing else f"/usr/bin/{name}"

    return runner, which


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case(case: dict[str, Any], tmp_path: Path) -> None:
    spec = cast(dict[str, Any], case["input"])
    if spec.get("uv_lock"):
        (tmp_path / "uv.lock").write_text("")
    if bun := spec.get("bun"):
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "bun.lock").write_text("")
        if bun != "empty-newer":
            (tmp_path / "node_modules" / "left-pad").mkdir()
        os.utime(tmp_path / "bun.lock" if bun != "stale" else tmp_path / "node_modules", (1, 1))
    runner, which = world(case)
    config = cast(dict[str, Any], spec.get("config", {}))
    results = preflight(tmp_path, config, runner, which, str(spec.get("system", "linux")))
    red = [r.line() for r in results if r.blocks]
    warned = [r.line() for r in results if not r.ok and not r.required]
    if note := case.get("note"):
        assert any(note in r.line() for r in results), [r.line() for r in results]
    if case["expect"] == "pass":
        assert not red, red
        assert all(case.get("reason", "") in line for line in warned), warned
        if case.get("reason") and not note:
            assert warned, "a warn line was expected"
        assert verdict(results).startswith("preflight: PASS")
    else:
        assert any(case["reason"] in line for line in red), red
        assert verdict(results).startswith("preflight: FAIL")


def test_json_prints_only_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from preflight import main

    (tmp_path / "preflight.toml").write_text('repos = []\n[tools]\nno-such-tool-xyz = "1"\n')
    assert main(["--root", str(tmp_path), "--json"]) == 1
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[-1]["pass"] is False
    assert records[-1]["verdict"].startswith("preflight: FAIL")
