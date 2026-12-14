import itertools
import json
import re
import statistics
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from fnmatch import fnmatchcase
from operator import attrgetter
from pathlib import Path
from typing import cast

from ruamel.yaml import YAML

PROJECTS = Path("~/.claude/projects").expanduser()
OWNER_RULES = Path("~/.config/interrupts/owner.yml").expanduser()
SETTINGS = Path("~/.claude/settings.json").expanduser()
USAGE = (
    "usage: interrupts.py START END [--root DIR] [--owner-rules FILE] [--settings FILE] [--json]"
    " (dates as YYYY-MM-DD, inclusive)"
)

HOOK_DENY = "hook_deny"
HOOK_CRASH = "hook_crash"
STOP_BLOCK = "stop_block"
CLASSIFIER = "classifier_denial"
PERMISSION = "permission_prompt"
ASKS_OWNER = "asks_owner"
TYPES = (HOOK_DENY, HOOK_CRASH, STOP_BLOCK, CLASSIFIER, PERMISSION, ASKS_OWNER)
LABELS = {
    HOOK_DENY: "PreToolUse hook deny",
    HOOK_CRASH: "Hook crash",
    STOP_BLOCK: "Stop-hook block",
    CLASSIFIER: "Auto-mode classifier denial",
    PERMISSION: "Permission prompt or deny rule",
    ASKS_OWNER: "Turn ends asking the owner",
}

PARSED_TYPES = ('"type":"user"', '"type":"assistant"', '"type":"attachment"', '"type":"system"')
PRE_TOOL_HOOK = re.compile(
    r"^PreToolUse:(?P<tool>\S+) hook error: (?:\[command hook (?P<n>\d+)\]: )?(?P<body>.*)", re.S
)
CRASH = re.compile(
    r"Traceback \(most recent call last\)|can't open file|No such file or directory|command not found"
    r"|is in neither|could not read its rules|ModuleNotFoundError|ImportError|SyntaxError|\[Errno \d+\]"
    r"|exited with code|appears to be missing",
)
DIRECTIVES = re.compile(r"\bdirectives? (\d+(?:(?:, | and )\d+)*)")
CLASSIFIER_DENY = re.compile(r"denied by the Claude Code auto mode classifier\. Reason: (\[[^\]]+\])")
CLASSIFIER_NO_VERDICT = re.compile(r"auto mode classifier gave no verdict(?: for \S+)?[:(]\s*(?:the )?([^,.)]+)")
PROMPT_DENIED = re.compile(r"^Permission to use (\S+) (?:with command (\S+).*has been denied|denied by (.*))", re.S)
NEEDS_MARKER = re.compile(r"\bNEEDS [A-Z]{2,}\b")
GO_AHEAD = re.compile(
    r"^\W*(should i|shall i|want me to|do you want me to|can i|may i|ok to|okay to|go ahead|proceed|ready to"
    r"|commit|merge|land|push|start|ship|release|deploy|run)\b",
    re.I,
)
VERIFY_COMMAND = re.compile(
    r"\b(pytest|gate\.py|gate|land|ruff|pyright|evals?/run|test|tests|check|build\.sh|curl|bun test|tsc|smoke)\b"
)
VERIFIED_TEXT = re.compile(r"\b(pass(?:ed|es|ing)?|green|verified|landed|merged|confirmed|all checks|0 failed)\b", re.I)
STOP_CAP = re.compile(r"A hook blocked the turn from ending (\d+) consecutive times")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
HOME = re.compile(r"(/Users/|/home/|[A-Za-z]:\\Users\\)[A-Za-z0-9._-]+")
SECRET_TOKENS = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|glpat-[A-Za-z0-9_-]{20,}"
    r"|ya29\.[A-Za-z0-9._-]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret|authorization)"
    r"(\"?\s*[:=]\s*\"?)([^\s\"',;&]+)"
)
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/-]{12,}=*")
LONG_OPAQUE = re.compile(r"\b(?=[A-Za-z0-9+_-]*\d)(?=[A-Za-z0-9+_-]*[A-Za-z])[A-Za-z0-9+_-]{40,}={0,2}")
WORKSPACE_PROJECT = re.compile(r"(~/workspace/)[A-Za-z0-9._-]+")
REPO_REF = re.compile(r"\b[\w.-]+/[\w.-]+#\d+")
SUBCOMMANDS = re.compile(r"&&|\|\||;|\||\n")
DENY_ENTRY = re.compile(r"^Bash\((.*)\)$")
EXCERPT_CHARS = 180
EXCERPTS_PER_TYPE = 2


def as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def as_text(value: object) -> str:
    if isinstance(value, str):
        return value
    parts = [str(as_dict(item).get("text", "")) for item in as_list(value)]
    return "\n".join(part for part in parts if part)


def owner_patterns(path: Path | None) -> list[re.Pattern[str]]:
    if path is None or not path.is_file():
        return []
    load = cast(Callable[[str], object], attrgetter("load")(YAML(typ="safe")))
    data = as_dict(load(path.read_text(encoding="utf-8")))
    patterns: list[re.Pattern[str]] = []
    for rule in as_list(data.get("rules")):
        regex = as_dict(rule).get("pattern-regex")
        if isinstance(regex, str):
            patterns.append(re.compile(regex))
    return patterns


@dataclass
class Redactor:
    owner: list[re.Pattern[str]]

    def __call__(self, text: str) -> str:
        text = PRIVATE_KEY.sub("<private-key>", text)
        text = EMAIL.sub("<email>", text)
        text = HOME.sub("~", text)
        text = WORKSPACE_PROJECT.sub(r"\1<project>", text)
        text = REPO_REF.sub("<repo>#N", text)
        text = SECRET_TOKENS.sub("<secret>", text)
        text = BEARER.sub(lambda match: f"{match.group(1)} <secret>", text)
        text = SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}{match.group(2)}<secret>", text)
        text = LONG_OPAQUE.sub("<opaque>", text)
        for pattern in self.owner:
            text = pattern.sub("<owner>", text)
        return text


@dataclass
class Event:
    kind: str
    rule: str
    session: str
    text: str


@dataclass
class Turn:
    asked: str | None = None
    final_text: str = ""
    verified_command: bool = False
    blocked_at_end: bool = False


@dataclass
class Session:
    session_id: str
    turns: list[Turn] = field(default_factory=lambda: [])
    events: list[Event] = field(default_factory=lambda: [])
    stop_caps: int = 0


def with_directives(label: str, text: str) -> str:
    found = DIRECTIVES.search(text)
    return f"{label} (directive {found.group(1)})" if found else label


def first_clause(text: str, words: int = 8) -> str:
    clause = re.split(r"(?<=[.;:])\s|\n", text.strip(), maxsplit=1)[0]
    return " ".join(clause.split()[:words]).rstrip(".:;,")


def pre_tool_hook(text: str) -> tuple[str, str] | None:
    match = PRE_TOOL_HOOK.match(text)
    if match is None:
        return None
    tool, body = match.group("tool"), match.group("body").strip()
    if CRASH.search(body):
        script = re.search(r"[\w.-]+\.(?:py|ts|sh)\b", body)
        name = script.group(0) if script else f"command hook {match.group('n') or '?'}"
        return HOOK_CRASH, f"PreToolUse:{tool} {name}"
    harness = re.match(r"harness guard \(([^)]+)\)", body)
    if harness:
        return HOOK_DENY, with_directives(f"harness guard ({harness.group(1)})", body)
    if body.startswith("guard:"):
        return HOOK_DENY, with_directives(f"guard.py: {first_clause(body[6:], 4)}", body)
    return HOOK_DENY, f"{tool}: {first_clause(body)}"


def deny_rules(path: Path | None) -> list[str]:
    if path is None or not path.is_file():
        return []
    entries = as_list(as_dict(as_dict(json.loads(path.read_text(encoding="utf-8"))).get("permissions")).get("deny"))
    return [str(entry) for entry in entries if DENY_ENTRY.match(str(entry))]


def matched_deny(command: str, deny: list[str]) -> str | None:
    parts = [command.strip(), *(part.strip() for part in SUBCOMMANDS.split(command))]
    for entry in deny:
        pattern = DENY_ENTRY.match(entry)
        if pattern and any(fnmatchcase(part, pattern.group(1)) for part in parts if part):
            return entry
    return None


def permission(text: str, tool: str, kind: str, deny: list[str]) -> str | None:
    match = PROMPT_DENIED.match(text)
    if match and match.group(2):
        prefix = f"Permission to use {match.group(1)} with command "
        command = text.removeprefix(prefix).removesuffix(" has been denied.")
        entry = matched_deny(command, deny)
        return f"settings deny {entry}" if entry else f"deny rule or declined prompt: {match.group(1)}"
    if match:
        return f"denied by {first_clause(match.group(3))}"
    if text.startswith("The user doesn't want to proceed") or text.startswith("User rejected tool use"):
        return f"user rejected: {tool}"
    if text.startswith("Nothing was started") and "trust" in text:
        return f"trust-repository prompt: {tool}"
    if "denied by a built-in Claude Code safety check" in text:
        return f"built-in safety check: {tool}"
    if text.startswith("This session is isolated in the worktree"):
        return f"built-in worktree isolation: {tool}"
    if text.startswith("Tool permission request failed"):
        return f"prompt failed: {tool}"
    if kind == "user-rejected":
        return f"user rejected: {tool}"
    if kind == "permission-rule":
        return f"deny rule: {tool}"
    return None


def tool_result(text: str, tool: str, kind: str, deny: list[str]) -> tuple[str, str] | None:
    hooked = pre_tool_hook(text)
    if hooked:
        return hooked
    denied = CLASSIFIER_DENY.search(text)
    if denied:
        return CLASSIFIER, f"{denied.group(1)} on {tool}"
    no_verdict = CLASSIFIER_NO_VERDICT.search(text)
    if no_verdict:
        return CLASSIFIER, f"no verdict ({first_clause(no_verdict.group(1), 6)}) on {tool}"
    rule = permission(text, tool, kind, deny)
    return (PERMISSION, rule) if rule else None


def stop_rule(text: str) -> str:
    if text.startswith("Scorecard:"):
        return with_directives("autonomy Stop scorecard: definition of done not true", text)
    if text.startswith("Settled ("):
        settled = re.match(r"Settled \(([^)]+)\)", text)
        return with_directives(f"autonomy settled decision {settled.group(1) if settled else ''}".strip(), text)
    if "Your turn ends asking" in text:
        return with_directives("stop_gate: turn ends asking for approval", text)
    if text.startswith("The gate is red"):
        return "stop_gate.py: gate red on the diff"
    if text.startswith("The goal checker is red"):
        return "stop_gate.py: goal checker red (directive 01)"
    return with_directives(f"Stop: {first_clause(text)}", text)


def attachment(record: dict[str, object]) -> tuple[str, str, str] | None:
    item = as_dict(record.get("attachment"))
    kind, event = str(item.get("type", "")), str(item.get("hookEvent", ""))
    if kind == "hook_blocking_error" and event in {"Stop", "SubagentStop"}:
        text = str(as_dict(item.get("blockingError")).get("blockingError", ""))
        return STOP_BLOCK, stop_rule(text), text
    if kind == "hook_non_blocking_error":
        stderr = str(item.get("stderr", "")).strip()
        rule = f"{item.get('hookName', event)} {item.get('command', 'hook')} exit {item.get('exitCode', '?')}"
        return HOOK_CRASH, rule, stderr
    if kind == "hook_cancelled":
        rule = f"{item.get('hookName', event)} {item.get('command', 'hook')} timed out after {item.get('timeoutMs')} ms"
        return HOOK_CRASH, rule, json.dumps({key: item.get(key) for key in ("hookName", "durationMs", "timeoutMs")})
    return None


def is_prompt(record: dict[str, object]) -> bool:
    if record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return False
    content = as_dict(record.get("message")).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    blocks = [as_dict(block) for block in as_list(content)]
    return bool(blocks) and all(block.get("type") != "tool_result" for block in blocks)


def in_range(record: dict[str, object], start: date, end: date) -> bool:
    stamp = record.get("timestamp")
    if not isinstance(stamp, str):
        return False
    try:
        day = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date()
    except ValueError:
        return False
    return start <= day <= end


def records(path: Path) -> Iterator[dict[str, object]]:
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not any(marker in line for marker in PARSED_TYPES):
                continue
            try:
                record = as_dict(json.loads(line))
            except ValueError:
                continue
            if record.get("type") in {"user", "assistant", "attachment", "system"}:
                yield record


def asked_in(text: str) -> str | None:
    if NEEDS_MARKER.search(text):
        return "NEEDS <owner> marker"
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if lines and lines[-1].rstrip("*_ )").endswith("?"):
        return "go-ahead question" if GO_AHEAD.search(lines[-1]) else "other trailing question"
    return None


def assistant(record: dict[str, object], turn: Turn, tools: dict[str, tuple[str, dict[str, object]]]) -> None:
    for block in as_list(as_dict(record.get("message")).get("content")):
        item = as_dict(block)
        if item.get("type") == "text" and str(item.get("text", "")).strip():
            turn.final_text = str(item["text"])
            turn.blocked_at_end = False
        if item.get("type") != "tool_use":
            continue
        name, payload = str(item.get("name", "")), as_dict(item.get("input"))
        tools[str(item.get("id", ""))] = (name, payload)
        if name == "AskUserQuestion" and turn.asked is None:
            turn.asked = "AskUserQuestion"
        if name.endswith("__wrap_up") and str(payload.get("ask", "")).strip() and turn.asked is None:
            turn.asked = "wrap_up ask"


def read_session(path: Path, start: date, end: date, deny: list[str]) -> Session | None:
    session = Session(session_id=path.stem)
    tools: dict[str, tuple[str, dict[str, object]]] = {}
    turn: Turn | None = None
    for record in records(path):
        if record.get("isSidechain") or not in_range(record, start, end):
            continue
        kind = record.get("type")
        if kind == "user" and is_prompt(record):
            turn = Turn()
            session.turns.append(turn)
            continue
        if turn is None:
            continue
        if kind == "assistant":
            assistant(record, turn, tools)
        elif kind == "user":
            user(record, turn, tools, session, deny)
        elif kind == "attachment":
            found = attachment(record)
            if found:
                session.events.append(Event(found[0], found[1], session.session_id, found[2]))
                turn.blocked_at_end = found[0] == STOP_BLOCK
        elif kind == "system":
            cap = STOP_CAP.search(str(record.get("content", "")))
            if cap:
                session.stop_caps += 1
                turn.blocked_at_end = True
    if not session.turns:
        return None
    for each in session.turns:
        final_ask = asked_in(each.final_text)
        each.asked = final_ask if final_ask == "NEEDS <owner> marker" else each.asked or final_ask
        if each.asked:
            session.events.append(Event(ASKS_OWNER, each.asked, session.session_id, last_lines(each.final_text)))
    return session


def last_lines(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return " / ".join(lines[-2:])


def user(
    record: dict[str, object],
    turn: Turn,
    tools: dict[str, tuple[str, dict[str, object]]],
    session: Session,
    deny: list[str],
) -> None:
    kind = str(record.get("toolDenialKind", ""))
    for block in as_list(as_dict(record.get("message")).get("content")):
        item = as_dict(block)
        if item.get("type") != "tool_result":
            continue
        name, payload = tools.get(str(item.get("tool_use_id", "")), ("?", {}))
        text = as_text(item.get("content"))
        if not item.get("is_error"):
            if name == "Bash" and VERIFY_COMMAND.search(str(payload.get("command", ""))):
                turn.verified_command = True
            continue
        found = tool_result(text, name, kind, deny)
        if found:
            session.events.append(Event(found[0], found[1], session.session_id, text))


def self_advanced(session: Session) -> bool:
    last = session.turns[-1]
    if last.asked or last.blocked_at_end or not last.final_text.strip():
        return False
    return last.verified_command or bool(VERIFIED_TEXT.search(last.final_text))


def transcripts(root: Path, start: date) -> list[Path]:
    floor = datetime.combine(start, datetime.min.time()).timestamp()
    return sorted(path for path in root.glob("*/*.jsonl") if path.stat().st_mtime >= floor)


def summarize(sessions: list[Session], redact: Redactor) -> dict[str, object]:
    events = [event for session in sessions for event in session.events]
    by_type: dict[str, object] = {}
    for kind in TYPES:
        chosen = [event for event in events if event.kind == kind]
        rules = Counter(redact(event.rule) for event in chosen)
        excerpts: list[str] = []
        for rule, _ in rules.most_common(EXCERPTS_PER_TYPE):
            event = next(event for event in chosen if redact(event.rule) == rule)
            excerpt = " ".join(redact(event.text).split())
            excerpts.append(excerpt[:EXCERPT_CHARS] + ("…" if len(excerpt) > EXCERPT_CHARS else ""))
        by_type[kind] = {
            "label": LABELS[kind],
            "count": len(chosen),
            "sessions": len({event.session for event in chosen}),
            "rules": [{"rule": rule, "count": count} for rule, count in rules.most_common()],
            "excerpts": excerpts,
        }
    per_session = [len(session.events) for session in sessions]
    advanced = sum(self_advanced(session) for session in sessions)
    return {
        "sessions": len(sessions),
        "turns": sum(len(session.turns) for session in sessions),
        "interrupts": len(events),
        "interrupts_per_session": round(len(events) / len(sessions), 2) if sessions else 0.0,
        "median_interrupts_per_session": statistics.median(per_session) if per_session else 0,
        "sessions_with_interrupts": sum(1 for count in per_session if count),
        "self_advance_rate": round(advanced / len(sessions), 3) if sessions else 0.0,
        "self_advanced_sessions": advanced,
        "stop_block_caps_hit": sum(session.stop_caps for session in sessions),
        "types": by_type,
    }


def markdown(summary: dict[str, object], start: date, end: date) -> str:
    lines = [
        f"Transcripts {start}..{end}: {summary['sessions']} sessions, {summary['turns']} turns, "
        f"{summary['interrupts']} interrupts",
        f"- interrupts per session: {summary['interrupts_per_session']} "
        f"(median {summary['median_interrupts_per_session']}; {summary['sessions_with_interrupts']} sessions had any)",
        f"- self-advance rate: {summary['self_advance_rate']} "
        f"({summary['self_advanced_sessions']}/{summary['sessions']} sessions ended done and verified, no question)",
        f"- Stop-hook block cap hit (9 blocks in a row, then overridden): {summary['stop_block_caps_hit']}",
        "",
        "| type | count | sessions |",
        "|---|---|---|",
    ]
    types = as_dict(summary["types"])
    for kind in TYPES:
        item = as_dict(types[kind])
        lines.append(f"| {item['label']} | {item['count']} | {item['sessions']} |")
    for kind in TYPES:
        item = as_dict(types[kind])
        lines += ["", f"### {item['label']} ({item['count']})", "", "| rule | count |", "|---|---|"]
        for rule in as_list(item["rules"]):
            entry = as_dict(rule)
            lines.append(f"| {str(entry['rule']).replace('|', '/')} | {entry['count']} |")
        lines.append("")
        lines += [f"> {excerpt}" for excerpt in cast(list[str], item["excerpts"])] or ["(no excerpts)"]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Options:
    start: date
    end: date
    root: Path
    owner_rules: Path
    settings: Path
    as_json: bool


def parse(args: list[str]) -> Options:
    options = dict(itertools.pairwise(args))
    dates = [arg for arg in args if re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg)]
    if len(dates) != 2:
        raise SystemExit(USAGE)
    return Options(
        start=date.fromisoformat(dates[0]),
        end=date.fromisoformat(dates[1]),
        root=Path(options.get("--root", str(PROJECTS))).expanduser(),
        owner_rules=Path(options.get("--owner-rules", str(OWNER_RULES))).expanduser(),
        settings=Path(options.get("--settings", str(SETTINGS))).expanduser(),
        as_json="--json" in args,
    )


def main(args: list[str]) -> int:
    options = parse(args)
    redact = Redactor(owner_patterns(options.owner_rules))
    deny = deny_rules(options.settings)
    sessions = [
        session
        for path in transcripts(options.root, options.start)
        if (session := read_session(path, options.start, options.end, deny))
    ]
    summary = summarize(sessions, redact)
    text = markdown(summary, options.start, options.end)
    sys.stdout.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n" if options.as_json else text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
