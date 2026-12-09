import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

FIXTURES = Path("evals/fixtures/interrupts")
HOOKS_PATH = "core." + "hooksPath"


def run(tmp_path: Path, *extra: str) -> dict[str, object]:
    settings = tmp_path / "settings.json"
    deny = ["Bash(rm -rf *)", f"Bash(*{HOOKS_PATH}*)"]
    settings.write_text(json.dumps({"permissions": {"deny": deny}}), encoding="utf-8")
    owner = tmp_path / "owner.yml"
    owner.write_text("rules:\n  - id: owner\n    pattern-regex: (?i)\\bquinn\\b\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "evals/interrupts.py",
            "2026-12-01",
            "2026-12-08",
            "--root",
            str(tmp_path / "projects"),
            "--settings",
            str(settings),
            "--owner-rules",
            str(owner),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return cast(dict[str, object], json.loads(result.stdout)) if "--json" in extra else {"text": result.stdout}


def types_of(summary: dict[str, object]) -> dict[str, dict[str, object]]:
    return cast(dict[str, dict[str, object]], summary["types"])


def rules_of(summary: dict[str, object], kind: str) -> dict[str, int]:
    entries = cast(list[dict[str, object]], types_of(summary)[kind]["rules"])
    return {str(entry["rule"]): cast(int, entry["count"]) for entry in entries}


def copy_fixtures(tmp_path: Path) -> None:
    shutil.copytree(FIXTURES, tmp_path / "projects")


def test_each_interrupt_type_is_counted_with_the_rule_that_fired(tmp_path: Path) -> None:
    copy_fixtures(tmp_path)
    summary = run(tmp_path, "--json")
    counts = {kind: item["count"] for kind, item in types_of(summary).items()}
    assert counts == {
        "hook_deny": 2,
        "hook_crash": 3,
        "stop_block": 2,
        "classifier_denial": 2,
        "permission_prompt": 4,
        "asks_owner": 5,
    }
    assert rules_of(summary, "hook_deny") == {
        "guard.py: no force push (directive 05, 25)": 1,
        "harness guard (structured) (directive 08)": 1,
    }
    assert rules_of(summary, "hook_crash") == {
        "PreToolUse:Bash guard.py": 1,
        "Stop command hook 3 exit 2": 1,
        "Stop command hook 2 timed out after 30000 ms": 1,
    }
    assert rules_of(summary, "stop_block") == {
        "stop_gate: turn ends asking for approval (directive 26)": 1,
        "autonomy Stop scorecard: definition of done not true": 1,
    }
    assert rules_of(summary, "classifier_denial") == {
        "[Undermining Oversight] on mcp__ccd_session__start_session": 1,
        "no verdict (another call in this response was) on SendMessage": 1,
    }
    assert rules_of(summary, "permission_prompt") == {
        "settings deny Bash(rm -rf *)": 1,
        f"settings deny Bash(*{HOOKS_PATH}*)": 1,
        "user rejected: Bash": 1,
        "trust-repository prompt: mcp__ccd_session__start_session": 1,
    }
    assert rules_of(summary, "asks_owner") == {
        "NEEDS <owner> marker": 1,
        "AskUserQuestion": 1,
        "wrap_up ask": 1,
        "go-ahead question": 1,
        "other trailing question": 1,
    }


def test_metrics_cover_sessions_in_range_only(tmp_path: Path) -> None:
    copy_fixtures(tmp_path)
    summary = run(tmp_path, "--json")
    assert summary["sessions"] == 6
    assert summary["turns"] == 8
    assert summary["interrupts"] == 18
    assert summary["interrupts_per_session"] == 3.0
    assert summary["self_advanced_sessions"] == 2
    assert summary["self_advance_rate"] == 0.333
    assert summary["stop_block_caps_hit"] == 1


def test_excerpts_are_short_and_redacted(tmp_path: Path) -> None:
    email = "someone" + "@" + "gmail.com"
    token = "ghp_" + "a1B2" * 9
    home = "/Users/" + "quinn"
    text = f"Sent {email} with {token} and password=hunter2xyz from {home}/workspace/demo for Quinn. " + "x " * 200
    block = {"type": "hook_blocking_error", "hookEvent": "Stop", "blockingError": {"blockingError": text}}
    rows = [
        {"type": "user", "timestamp": "2026-12-06T12:00:00Z", "message": {"role": "user", "content": "Go."}},
        {"type": "attachment", "timestamp": "2026-12-06T12:00:01Z", "attachment": block},
    ]
    leak = tmp_path / "projects" / "proj-c" / "leak.jsonl"
    leak.parent.mkdir(parents=True)
    leak.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
    output = str(run(tmp_path)["text"])
    for secret in (email, token, "hunter2xyz", home, "Quinn"):
        assert secret not in output
    for marker in ("<email>", "<secret>", "~/workspace/<project>", "<owner>"):
        assert marker in output
    excerpts = [line for line in output.splitlines() if line.startswith("> ")]
    assert len(excerpts) == 1
    assert len(excerpts[0]) <= 200
