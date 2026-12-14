from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO, cast

from autonomy.transcript import Signals, is_go_no_go, last_line, load_signals, read_records

DECISIONS_PATH = Path(__file__).with_name("decisions.toml")
TAIL_RECORDS = 400
RECOMMENDED = "(Recommended)"

Json = dict[str, Any]


@dataclass(frozen=True)
class Decision:
    id: str
    when: tuple[re.Pattern[str], ...]
    answer: str


def load_decisions(path: Path = DECISIONS_PATH) -> list[Decision]:
    raw = tomllib.loads(path.read_text())
    return [
        Decision(id=str(d["id"]), when=tuple(re.compile(p) for p in d["when"]), answer=str(d["answer"]))
        for d in cast(list[Json], raw.get("decision", []))
    ]


def settled(text: str, decisions: list[Decision]) -> Decision | None:
    return next((d for d in decisions if any(p.search(text) for p in d.when)), None)


def last_assistant_text(transcript: Path) -> str:
    records = list(read_records(transcript))[-TAIL_RECORDS:]
    for record in reversed(records):
        if record.get("type") == "user" and not record.get("isMeta"):
            message = record.get("message")
            content = cast(Json, message).get("content") if isinstance(message, dict) else None
            if isinstance(content, str) or (
                isinstance(content, list)
                and any(isinstance(b, dict) and cast(Json, b).get("type") == "text" for b in cast(list[Any], content))
            ):
                return ""
        if record.get("type") != "assistant":
            continue
        message = cast(Json, record.get("message") or {})
        for block in reversed(cast(list[Json], message.get("content") or [])):
            if block.get("type") == "text" and str(block.get("text", "")).strip():
                return str(block["text"])
    return ""


def stop_reason(payload: Json, signals: Signals, decisions: list[Decision]) -> str | None:
    if payload.get("stop_hook_active"):
        return None
    text = str(payload.get("last_assistant_message") or "")
    if not text and payload.get("transcript_path"):
        path = Path(str(payload["transcript_path"]))
        text = last_assistant_text(path) if path.exists() else ""
    line = last_line(text)
    if not line.endswith("?") or signals.needs_david_marker in line:
        return None
    decision = settled(line, decisions)
    if decision is not None:
        return f"Settled (decisions.toml#{decision.id}): {decision.answer} Act on it and verify; do not ask."
    if is_go_no_go(line, signals):
        return (
            "Your turn ends asking David to approve work he already asked for (directive 26). "
            "Do it now, or the option you would recommend, and verify it. If it truly needs David — spending money, deleting what cannot come back, "
            "credentials, or an outward action he did not request — end with one line starting "
            f"'{signals.needs_david_marker}:' naming what only he can do."
        )
    return None


def ask_reason(payload: Json, signals: Signals, decisions: list[Decision]) -> str | None:
    tool_input = cast(Json, payload.get("tool_input") or {})
    for question in cast(list[Json], tool_input.get("questions") or []):
        text = str(question.get("question", ""))
        if signals.needs_david_marker in text:
            continue
        decision = settled(text, decisions)
        if decision is not None:
            return f"Settled (decisions.toml#{decision.id}): {decision.answer} Proceed without asking."
        labels = [str(o.get("label", "")) for o in cast(list[Json], question.get("options") or [])]
        recommended = next((label for label in labels if RECOMMENDED in label), None)
        if recommended is not None:
            return (
                f"You already recommend '{recommended}' for '{text}'. Take it, say so in one line, and keep going "
                "(directive 26: David took the recommended option or moved on in most mined asks). "
                f"Ask only if the choice needs David — put '{signals.needs_david_marker}:' in the question."
            )
    return None


def ask_payload(agent: str) -> Json:
    questions: list[Json] = []
    for line in agent.lstrip("…").splitlines():
        text, _, labels = line.rpartition(" [")
        options = [{"label": label.strip()} for label in labels.rstrip("]").split(" | ")] if text else []
        questions.append({"question": text or line, "options": options})
    return {"tool_input": {"questions": questions}}


def replay(event: Json, signals: Signals, decisions: list[Decision]) -> str | None:
    if event["kind"] == "question":
        reason = ask_reason(ask_payload(str(event["agent"])), signals, decisions)
    elif event["kind"] == "closing_question":
        reason = stop_reason({"last_assistant_message": event["agent"]}, signals, decisions)
    else:
        return None
    if reason is None:
        return None
    found = re.search(r"decisions\.toml#([\w-]+)", reason)
    if found:
        return found.group(1)
    return "recommended" if event["kind"] == "question" else "go-no-go"


def run(event: str, stdin: str, stdout: TextIO) -> int:
    payload = cast(Json, json.loads(stdin or "{}"))
    decisions = load_decisions()
    if event == "stop":
        reason = stop_reason(payload, load_signals(), decisions)
        if reason:
            stdout.write(json.dumps({"decision": "block", "reason": reason}))
        return 0
    reason = ask_reason(payload, load_signals(), decisions)
    if reason:
        stdout.write(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
    return 0
