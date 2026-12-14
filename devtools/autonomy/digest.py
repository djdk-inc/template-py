from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from autonomy.hooks import load_decisions, replay
from autonomy.transcript import is_correction, last_line, load_signals
from policy import Policy, RegistryError, load_registry

Row = dict[str, Any]
SAMPLES = 80
INTERRUPT_KINDS = ("question", "closing_question", "permission", "interrupt")


def since(events: Iterable[Row], start: str) -> list[Row]:
    return [e for e in events if str(e["ts"]) >= start]


def interrupts(events: Iterable[Row]) -> list[Row]:
    return [e for e in events if e["kind"] in INTERRUPT_KINDS or (e["kind"] == "followup" and e["correction"])]


def tool_head(agent: str) -> str:
    name, _, rest = agent.partition(": ")
    words = re.split(r"\s+", rest.strip())
    if name == "Bash":
        words = [w for w in words if w not in {"cd", "&&"} and "/" not in w][:2]
        return f"Bash: {' '.join(words)}"
    return name


def _one_line(text: str, limit: int = 220) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _table(counter: Counter[str], header: str) -> list[str]:
    lines = [f"| {header} | n |", "|---|---|"]
    lines += [f"| `{_one_line(k, 90)}` | {n} |" for k, n in counter.most_common(25)]
    return lines


def _samples(rows: list[Row], title: str, agent_of: Callable[[Row], object]) -> list[str]:
    if not rows:
        return []
    lines = [f"## {title} ({len(rows)})", ""]
    for e in sorted(rows, key=lambda r: str(r["ts"]), reverse=True)[:SAMPLES]:
        lines.append(f"- `{e['id']}` {str(e['ts'])[:10]} **{e['project']}** — {_one_line(str(agent_of(e)))}")
        if e["answer"]:
            lines.append(f"  - David: {_one_line(e['answer'])}")
    return [*lines, ""]


def replay_section(rows: list[Row]) -> list[str]:
    signals = load_signals()
    decisions = load_decisions()
    asks = [e for e in rows if e["kind"] in ("question", "closing_question")]
    held = [(e, rule) for e in asks if (rule := replay(e, signals, decisions)) is not None]
    by_rule = Counter(rule for _, rule in held)
    risky = [e for e, _ in held if is_correction(str(e["answer"]), signals)]
    lines = [
        "## Hook replay",
        "",
        f"The stop and ask hooks would have held {len(held)} of {len(asks)} questions.",
        "",
        "| rule | held |",
        "|---|---|",
        *[f"| {rule} | {n} |" for rule, n in by_rule.most_common()],
        "",
        f"Held where David's reply was a correction ({len(risky)}): check the rule did not settle the wrong way.",
        "",
    ]
    for e in risky[:SAMPLES]:
        lines.append(f"- `{e['id']}` {_one_line(last_line(str(e['agent'])))}")
        lines.append(f"  - David: {_one_line(e['answer'])}")
    return [*lines, ""]


REPLIED_KINDS = ("question", "closing_question", "followup", "interrupt")


def _corrected(e: Row) -> bool:
    return bool(e["correction"]) or e["kind"] == "interrupt"


def _names(policy_id: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(policy_id)}(?![\w-])", text) is not None


def _matches(policy: Policy, e: Row) -> bool:
    text = "\n".join(str(e[k]) for k in ("agent", "answer", "detail"))
    return _names(policy.id, str(e["agent"])) or any(re.search(p, text) for p in policy.when)


def policy_section(rows: list[Row], registries: list[Path], start: str) -> list[str]:
    """Directive 28: proposals only, nothing edited. Rung 0 climbs on hits with no false positives; a correction
    of a turn that acted on a rung 1-2 rule (the turn names its id) contradicts it and proposes a drop."""
    lines = ["## Policy ladder proposals", ""]
    if not registries:
        return [*lines, "No policy.toml found; nothing to propose.", ""]
    lines += [
        (
            f"Proposals only; nothing was edited. Window: since {start}. A matching turn names the policy id or "
            "hits its `when`; a hit is one David corrected, a false positive one he let stand."
        ),
        "",
    ]
    replied = [e for e in rows if e["kind"] in REPLIED_KINDS]
    table = ["| repo | policy | hits | false positives | proposal |", "|---|---|---|---|---|"]
    contradicted: list[str] = []
    for path in registries:
        repo = path.parent.name
        try:
            policies = load_registry(path)
        except RegistryError as error:
            lines.append(f"- {repo}: policy.toml unreadable ({error}); fix it before the next digest")
            continue
        for p in policies:
            if p.rung == 0:
                matched = [e for e in replied if _matches(p, e)]
                hits = sum(1 for e in matched if _corrected(e))
                false = len(matched) - hits
                proposal = (
                    "climb to rung 1" if hits and not false else "hold: false positives" if false else "hold: no hits"
                )
                table.append(f"| {repo} | `{p.id}` | {hits} | {false} | {proposal} |")
                continue
            against = [e for e in replied if _corrected(e) and _names(p.id, str(e["agent"]))]
            if against:
                contradicted.append(f"- {repo} `{p.id}` (rung {p.rung}): drop to rung {p.rung - 1}")
                for e in against[:SAMPLES]:
                    contradicted.append(f"  - `{e['id']}` David: {_one_line(e['answer'])}")
    lines += ["### Rung 0 policies", "", *table, "", "### Rung 1–2 policies a correction contradicted", ""]
    lines += contradicted or ["None."]
    return [*lines, ""]


def render(events: list[Row], start: str, registries: list[Path] | None = None) -> str:
    rows = since(events, start)
    picked = interrupts(rows)
    by_kind = Counter(str(e["kind"]) for e in picked)
    by_project = Counter(str(e["project"]) for e in picked)
    humans = sum(1 for e in rows if e["kind"] != "blocked")
    go_no_go = [e for e in rows if e["kind"] == "closing_question" and e["detail"] == "go-no-go"]
    other_closing = [e for e in rows if e["kind"] == "closing_question" and e["detail"] != "go-no-go"]

    out = [
        f"# Interrupt digest since {start}",
        "",
        f"{len(picked)} interrupts over {humans} human turns ({len(rows)} events).",
        "",
        "| kind | n |",
        "|---|---|",
        *[f"| {k} | {n} |" for k, n in by_kind.most_common()],
        "",
        "## By project",
        "",
        *_table(by_project, "project"),
        "",
        "## Permission prompts by tool",
        "",
        *_table(Counter(tool_head(str(e["agent"])) for e in rows if e["kind"] == "permission"), "tool"),
        "",
        "## Blocked calls by tool and reason",
        "",
        *_table(
            Counter(f"{tool_head(str(e['agent']))} ← {e['detail']}" for e in rows if e["kind"] == "blocked"),
            "tool ← reason",
        ),
        "",
    ]
    out += replay_section(rows)
    out += policy_section(rows, registries or [], start)
    out += _samples([e for e in rows if e["kind"] == "question"], "AskUserQuestion", lambda e: e["agent"])
    out += _samples(go_no_go, "Go/no-go closing questions", lambda e: last_line(str(e["agent"])))
    out += _samples(other_closing, "Other closing questions", lambda e: last_line(str(e["agent"])))
    out += _samples([e for e in rows if e["kind"] == "interrupt"], "Interrupts", lambda e: e["agent"])
    out += _samples(
        [e for e in rows if e["kind"] == "followup" and e["correction"]],
        "Corrections",
        lambda e: last_line(str(e["agent"])),
    )
    return "\n".join(out)
