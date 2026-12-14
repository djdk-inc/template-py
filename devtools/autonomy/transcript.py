from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

SIGNALS_PATH = Path(__file__).with_name("signals.toml")
CONTEXT_CHARS = 400
AGENT_CHARS = 900
ANSWER_CHARS = 600
DETAIL_CHARS = 300

Json = dict[str, Any]


@dataclass(frozen=True)
class Signals:
    human_entrypoints: frozenset[str]
    synthetic_prefixes: tuple[str, ...]
    interrupt_prefix: str
    go_no_go: tuple[re.Pattern[str], ...]
    needs_david_marker: str
    correction: tuple[re.Pattern[str], ...]
    redact: tuple[re.Pattern[str], ...]


def load_signals(path: Path = SIGNALS_PATH) -> Signals:
    raw = tomllib.loads(path.read_text())
    return Signals(
        human_entrypoints=frozenset(raw["human_entrypoints"]),
        synthetic_prefixes=tuple(raw["synthetic_prefixes"]),
        interrupt_prefix=raw["interrupt_prefix"],
        go_no_go=tuple(re.compile(p) for p in raw["go_no_go"]),
        needs_david_marker=raw["needs_david_marker"],
        correction=tuple(re.compile(p) for p in raw["correction"]),
        redact=tuple(re.compile(p) for p in raw["redact"]),
    )


@dataclass(frozen=True)
class Event:
    id: str
    kind: str
    ts: str
    session: str
    project: str
    cwd: str
    branch: str
    context: str
    agent: str
    answer: str
    detail: str
    correction: bool = False


@dataclass
class _State:
    last_human: str = ""
    assistant_text: str = ""
    assistant_since_human: bool = False
    last_tool: str = ""
    interrupted: bool = False
    tools: dict[str, str] = field(default_factory=dict[str, str])
    asks: dict[str, str] = field(default_factory=dict[str, str])
    unanswered_ask: Json | None = None


def redact(text: str, signals: Signals) -> str:
    for pattern in signals.redact:
        text = pattern.sub("[REDACTED]", text)
    return text


def clip(text: str, limit: int, tail: bool = False) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:] if tail else text[:limit] + "…"


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else ""


def is_go_no_go(line: str, signals: Signals) -> bool:
    if not line.endswith("?") or signals.needs_david_marker in line:
        return False
    bare = line.lstrip("*_#> -").strip()
    return any(p.search(bare) for p in signals.go_no_go)


def is_correction(text: str, signals: Signals) -> bool:
    return any(p.search(text.strip()) for p in signals.correction)


def project_of(cwd: str) -> str:
    if "/scratch-workspaces/" in cwd:
        return "scratch"
    if "/workspace/" in cwd:
        name = cwd.split("/workspace/", 1)[1].split("/", 1)[0]
        return name.removesuffix("-worktrees") or "workspace"
    return Path(cwd).name or "home"


def _content_blocks(record: Json) -> list[Json]:
    message = record.get("message")
    if not isinstance(message, dict):
        return []
    content = cast(Json, message).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [cast(Json, b) for b in cast(list[Any], content) if isinstance(b, dict)]
    return []


def human_text(record: Json, signals: Signals) -> str | None:
    if record.get("type") != "user" or record.get("isSidechain") or record.get("isMeta"):
        return None
    if record.get("entrypoint") not in signals.human_entrypoints:
        return None
    blocks = _content_blocks(record)
    if any(b.get("type") == "tool_result" for b in blocks):
        return None
    text = "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text").strip()
    if not text or text.startswith(signals.synthetic_prefixes):
        return None
    return text


def _tool_summary(block: Json) -> str:
    raw = block.get("input")
    tool_input: Json = cast(Json, raw) if isinstance(raw, dict) else {}
    name = str(block.get("name", ""))
    for key in ("command", "file_path", "url", "pattern", "prompt", "description"):
        if key in tool_input:
            return f"{name}: {tool_input[key]}"
    return f"{name}: {json.dumps(tool_input)[:200]}"


def _ask_summary(block: Json) -> str:
    raw = block.get("input")
    tool_input: Json = cast(Json, raw) if isinstance(raw, dict) else {}
    parts: list[str] = []
    for q in cast(list[Json], tool_input.get("questions") or []):
        labels = " | ".join(str(o.get("label", "")) for o in cast(list[Json], q.get("options") or []))
        parts.append(f"{q.get('question', '')} [{labels}]")
    return "\n".join(parts)


def _ask_answer(result: Json) -> str | None:
    content = result.get("content")
    text = content if isinstance(content, str) else json.dumps(content)
    if any(marker in text for marker in ("sent a message instead", "did not answer", "STOP what you are doing")):
        return None
    if "the user said:" in text:
        return text.split("the user said:", 1)[1].strip()
    answered = re.findall(r'"=\s*"([^"]*)"', text)
    return " | ".join(answered) if answered else text


def _event_id(session: str, kind: str, ts: str, agent: str) -> str:
    return hashlib.sha256(f"{session}|{kind}|{ts}|{agent[:80]}".encode()).hexdigest()[:16]


def events_from_records(records: Iterator[Json], signals: Signals) -> Iterator[Event]:
    state = _State()
    meta: Json = {}

    def make(kind: str, ts: str, agent: str, answer: str = "", detail: str = "") -> Event:
        agent_text = redact(clip(agent, AGENT_CHARS, tail=True), signals)
        answer_text = redact(clip(answer, ANSWER_CHARS), signals)
        session = str(meta.get("sessionId", ""))
        cwd = str(meta.get("cwd", ""))
        return Event(
            id=_event_id(session, kind, ts, agent_text),
            kind=kind,
            ts=ts,
            session=session,
            project=project_of(cwd),
            cwd=cwd,
            branch=str(meta.get("gitBranch", "")),
            context=redact(clip(state.last_human, CONTEXT_CHARS), signals),
            agent=agent_text,
            answer=answer_text,
            detail=redact(clip(detail, DETAIL_CHARS), signals),
            correction=bool(answer_text) and is_correction(answer_text, signals),
        )

    for record in records:
        if record.get("isSidechain"):
            continue
        if record.get("cwd"):
            meta = record
        ts = str(record.get("timestamp", ""))
        kind = record.get("type")

        if kind == "assistant":
            for block in _content_blocks(record):
                if block.get("type") == "text" and str(block.get("text", "")).strip():
                    state.assistant_text = str(block["text"])
                    state.assistant_since_human = True
                elif block.get("type") == "tool_use":
                    state.assistant_since_human = True
                    block_id = str(block.get("id", ""))
                    state.tools[block_id] = _tool_summary(block)
                    state.last_tool = state.tools[block_id]
                    if block.get("name") == "AskUserQuestion":
                        state.asks[block_id] = _ask_summary(block)
            continue

        if kind != "user":
            continue

        decision = record.get("permissionDecision")
        for block in _content_blocks(record):
            if block.get("type") != "tool_result":
                continue
            tool_id = str(block.get("tool_use_id", ""))
            if tool_id in state.asks:
                question = state.asks.pop(tool_id)
                answer = _ask_answer(block)
                if answer is None:
                    state.unanswered_ask = {"ts": ts, "agent": question}
                else:
                    yield make("question", ts, question, answer)
            elif isinstance(decision, dict):
                decision_json = cast(Json, decision)
                source = str(decision_json.get("source", ""))
                verdict = str(decision_json.get("decision", ""))
                tool = state.tools.get(tool_id, "")
                if source.startswith("user"):
                    yield make("permission", ts, tool, verdict, f"{source} {decision_json.get('reasonCode', '')}")
                elif verdict == "reject":
                    yield make("blocked", ts, tool, "", str(decision_json.get("reasonCode", source)))

        text = human_text(record, signals)
        if text is None:
            continue
        if text.startswith(signals.interrupt_prefix):
            state.interrupted = True
            continue
        if state.unanswered_ask is not None:
            yield make("question", str(state.unanswered_ask["ts"]), str(state.unanswered_ask["agent"]), text)
            state.unanswered_ask = None
        elif state.interrupted:
            yield make("interrupt", ts, state.assistant_text or state.last_tool, text, state.last_tool)
        elif state.assistant_since_human:
            closing = last_line(state.assistant_text)
            if closing.endswith("?"):
                detail = "go-no-go" if is_go_no_go(closing, signals) else ""
                yield make("closing_question", ts, state.assistant_text, text, detail)
            else:
                yield make("followup", ts, state.assistant_text, text)
        state.last_human = text
        state.assistant_text = ""
        state.assistant_since_human = False
        state.interrupted = False


def read_records(path: Path) -> Iterator[Json]:
    with path.open(errors="ignore") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                yield cast(Json, record)


def session_files(root: Path) -> list[Path]:
    return sorted(root.glob("*/*.jsonl"))
