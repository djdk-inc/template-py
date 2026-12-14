from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from autonomy import hooks, main, store
from autonomy.transcript import load_signals

SIGNALS = load_signals()
DECISIONS = hooks.load_decisions()
CWD = "/Users/someone/workspace/widget-worktrees/fix"


def _base(ts: str) -> dict[str, Any]:
    return {"sessionId": "s1", "cwd": CWD, "gitBranch": "work/fix", "entrypoint": "claude-desktop", "timestamp": ts}


def human(ts: str, text: str) -> dict[str, Any]:
    return {**_base(ts), "type": "user", "message": {"role": "user", "content": text}}


def say(ts: str, text: str) -> dict[str, Any]:
    return {**_base(ts), "type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def tool(ts: str, tool_id: str, name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    block = {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}
    return {**_base(ts), "type": "assistant", "message": {"content": [block]}}


def result(ts: str, tool_id: str, content: str, decision: dict[str, str] | None = None) -> dict[str, Any]:
    record = {
        **_base(ts),
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id, "content": content}]},
    }
    if decision:
        record["permissionDecision"] = decision
    return record


def write_session(root: Path, records: list[dict[str, Any]]) -> Path:
    path = root / "-Users-someone-workspace-widget" / "s1.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


ASK = {
    "questions": [
        {
            "question": "Which store should orders use?",
            "options": [{"label": "JSONL file (Recommended)"}, {"label": "SQLite"}],
        }
    ]
}

SESSION = [
    human("2026-12-01T00:00:00Z", "build the widget exporter, token=abc123secret"),
    tool("2026-12-01T00:00:01Z", "t1", "Bash", {"command": "rm -rf build"}),
    result("2026-12-01T00:00:02Z", "t1", "ok", {"decision": "accept", "source": "user_temporary"}),
    tool("2026-12-01T00:00:03Z", "t2", "Bash", {"command": "uv run x"}),
    result(
        "2026-12-01T00:00:04Z",
        "t2",
        "denied",
        {"decision": "reject", "source": "config", "reasonCode": "bashMiss:too-complex"},
    ),
    tool("2026-12-01T00:00:05Z", "t3", "AskUserQuestion", ASK),
    result(
        "2026-12-01T00:00:06Z", "t3", 'The user answered: "Which store should orders use?"="JSONL file (Recommended)".'
    ),
    say("2026-12-01T00:00:07Z", "Exporter built and tests pass.\n\nShould I push the branch and land it?"),
    human("2026-12-01T00:00:08Z", "Yes, land it"),
    say("2026-12-01T00:00:09Z", "Landed."),
    {**human("2026-12-01T00:00:10Z", "Stop hook feedback: gate red"), "type": "user"},
    {**human("2026-12-01T00:00:11Z", "ignored subagent"), "isSidechain": True},
    say("2026-12-01T00:00:12Z", "Also cleaned the cache."),
    human("2026-12-01T00:00:13Z", "no, don't touch the cache"),
    tool("2026-12-01T00:00:14Z", "t4", "Bash", {"command": "sleep 100"}),
    human("2026-12-01T00:00:15Z", "[Request interrupted by user]"),
    human("2026-12-01T00:00:16Z", "use the fixture instead"),
]


def extract(tmp_path: Path, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    write_session(tmp_path / "projects", records)
    store.extract(tmp_path / "projects", tmp_path / "data", SIGNALS)
    return store.load_events(tmp_path / "data")


def test_every_interrupt_kind_is_mined_from_a_session(tmp_path: Path) -> None:
    events = extract(tmp_path, SESSION)
    kinds = [e["kind"] for e in events]
    assert kinds == ["permission", "blocked", "question", "closing_question", "followup", "interrupt"]
    by_kind = {e["kind"]: e for e in events}
    assert by_kind["permission"]["agent"] == "Bash: rm -rf build"
    assert by_kind["blocked"]["detail"] == "bashMiss:too-complex"
    assert by_kind["question"]["answer"] == "JSONL file (Recommended)"
    assert by_kind["closing_question"]["detail"] == "go-no-go"
    assert by_kind["closing_question"]["answer"] == "Yes, land it"
    assert by_kind["followup"]["correction"] is True
    assert by_kind["interrupt"]["answer"] == "use the fixture instead"
    assert all(e["project"] == "widget" for e in events)


def test_secrets_never_reach_the_event_store(tmp_path: Path) -> None:
    extract(tmp_path, SESSION)
    assert "abc123secret" not in (tmp_path / "data" / "events.jsonl").read_text()


def test_extract_is_incremental_and_idempotent(tmp_path: Path) -> None:
    first = extract(tmp_path, SESSION)
    again = extract(tmp_path, SESSION)
    assert len(again) == len(first)
    grown = extract(
        tmp_path, [*SESSION, say("2026-12-01T00:00:17Z", "Want me to commit it?"), human("2026-12-01T00:00:18Z", "yes")]
    )
    assert len(grown) == len(first) + 1


def test_a_question_answered_by_message_takes_the_message(tmp_path: Path) -> None:
    records = [
        human("2026-12-01T00:00:00Z", "plan it"),
        tool("2026-12-01T00:00:01Z", "t1", "AskUserQuestion", ASK),
        result("2026-12-01T00:00:02Z", "t1", "The user did not answer the questions."),
        human("2026-12-01T00:00:03Z", "whatever is simplest"),
    ]
    events = extract(tmp_path, records)
    assert [(e["kind"], e["answer"]) for e in events] == [("question", "whatever is simplest")]


def run_hook(event: str, payload: dict[str, Any]) -> dict[str, Any]:
    out = io.StringIO()
    hooks.run(event, json.dumps(payload), out)
    return json.loads(out.getvalue()) if out.getvalue() else {}


def test_stop_holds_a_go_no_go_ending_once() -> None:
    held = run_hook("stop", {"last_assistant_message": "All green.\n\nWant me to open the PR?"})
    assert held["decision"] == "block"
    assert run_hook("stop", {"last_assistant_message": "Want me to open the PR?", "stop_hook_active": True}) == {}


def test_stop_lets_real_blockers_and_plain_endings_through() -> None:
    assert run_hook("stop", {"last_assistant_message": "NEEDS DAVID: approve the $40 charge?"}) == {}
    assert run_hook("stop", {"last_assistant_message": "Done. Tests pass."}) == {}
    assert run_hook("stop", {"last_assistant_message": "Which of the two layouts reads better to you?"}) == {}


def test_stop_reads_the_transcript_when_no_message_is_given(tmp_path: Path) -> None:
    path = write_session(tmp_path, [human("t0", "go"), say("t1", "Built.\n\nShould I merge it?")])
    held = run_hook("stop", {"transcript_path": str(path)})
    assert "ship-the-work" in held["reason"]


def test_stop_answers_a_settled_question_with_the_ledger() -> None:
    held = run_hook("stop", {"last_assistant_message": "Should I install it as a launchd job?"})
    assert "no-launchd" in held["reason"]


def test_ask_takes_the_recommended_option() -> None:
    denied = run_hook("ask", {"tool_input": ASK})["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    assert "JSONL file (Recommended)" in denied["permissionDecisionReason"]


def test_ask_lets_an_open_question_through() -> None:
    open_question = {
        "questions": [{"question": "What should the app be called?", "options": [{"label": "A"}, {"label": "B"}]}]
    }
    assert run_hook("ask", {"tool_input": open_question}) == {}
    marked = {
        "questions": [{"question": "NEEDS DAVID: which card pays?", "options": [{"label": "Visa (Recommended)"}]}]
    }
    assert run_hook("ask", {"tool_input": marked}) == {}


def test_every_decision_names_its_evidence() -> None:
    import tomllib

    raw = tomllib.loads(hooks.DECISIONS_PATH.read_text())
    for decision in raw["decision"]:
        assert decision["evidence"], decision["id"]


def test_cli_extract_then_digest(tmp_path: Path, capsys: Any) -> None:
    write_session(tmp_path / "projects", SESSION)
    data = str(tmp_path / "data")
    assert main(["--data", data, "extract", "--root", str(tmp_path / "projects")]) == 0
    registry = tmp_path / "widget" / "policy.toml"
    registry.parent.mkdir()
    registry.write_text("")
    assert main(["--data", data, "digest", "--since", "2026-11-01", "--stdout", "--policy", str(registry)]) == 0
    text = capsys.readouterr().out
    assert "Hook replay" in text
    assert "would have held 2 of 2 questions" in text


POLICY_TOML = """
[[policy]]
id = "no-bare-stash"
rung = 0
location = "AGENTS.md#stash"
when = ['git stash(?! push)']

[[policy]]
id = "no-sleep-in-tests"
rung = 0
location = "AGENTS.md#sleep"
when = ['time\\.sleep']

[[policy]]
id = "no-eval"
rung = 1
location = "tools/semgrep.yml"
canary = "canaries/no_eval.py"
evidence = "autonomy digest 2026-11-01: 4 hits, 0 false positives"

[[policy]]
id = "PLR2004"
rung = 2
location = "pyproject.toml"
canary = "canaries/magic.py"
evidence = "autonomy digest 2026-11-01: 9 hits, 0 false positives"
"""

POLICY_SESSION = [
    human("2026-12-02T00:00:00Z", "fix the build"),
    say("2026-12-02T00:00:01Z", "Ran git stash to set the work aside."),
    human("2026-12-02T00:00:02Z", "no, never use a bare stash"),
    say("2026-12-02T00:00:03Z", "Used git stash push -u -m fix-tag instead."),
    human("2026-12-02T00:00:04Z", "thanks"),
    say("2026-12-02T00:00:05Z", "Added time.sleep(1) to the flaky test."),
    human("2026-12-02T00:00:06Z", "Looks good"),
    say("2026-12-02T00:00:07Z", "semgrep no-eval flagged calc.py, so I rewrote it without eval."),
    human("2026-12-02T00:00:08Z", "no, that eval was fine, revert it"),
]


def test_digest_proposes_policy_moves_and_edits_nothing(tmp_path: Path, capsys: Any) -> None:
    write_session(tmp_path / "projects", POLICY_SESSION)
    data = str(tmp_path / "data")
    registry = tmp_path / "widget" / "policy.toml"
    registry.parent.mkdir()
    registry.write_text(POLICY_TOML)
    assert main(["--data", data, "extract", "--root", str(tmp_path / "projects")]) == 0
    assert main(["--data", data, "digest", "--since", "2026-11-01", "--stdout", "--policy", str(registry)]) == 0
    text = capsys.readouterr().out
    assert "Window: since 2026-11-01" in text
    assert "| widget | `no-bare-stash` | 1 | 0 | climb to rung 1 |" in text
    assert "| widget | `no-sleep-in-tests` | 0 | 1 | hold: false positives |" in text
    assert "- widget `no-eval` (rung 1): drop to rung 0" in text
    assert "David: no, that eval was fine, revert it" in text
    assert "PLR2004" not in text
    assert registry.read_text() == POLICY_TOML


def test_digest_reports_an_unreadable_registry(tmp_path: Path, capsys: Any) -> None:
    registry = tmp_path / "widget" / "policy.toml"
    registry.parent.mkdir()
    registry.write_text("[[policy]]\nrung = 9\n")
    assert main(["--data", str(tmp_path / "data"), "digest", "--stdout", "--policy", str(registry)]) == 0
    assert "- widget: policy.toml unreadable" in capsys.readouterr().out
