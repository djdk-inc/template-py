import fnmatch
import json
import os
import re
import shlex
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / ".claude" / "settings.json"
MAC = ROOT / "docs" / "mac-settings.json"
CASES = ROOT / "tests" / "conformance" / "permissions.toml"
USAGE = "usage: scripts/permits.py replay|lint [--settings FILE] [--cases FILE] [--mode manual|auto]"

ALLOW = "allow"
ASK = "ask"
DENY = "deny"
PROMPT = "prompt"
CLASSIFIER = "classifier"
VERDICTS = (ALLOW, ASK, DENY, PROMPT)

SEPARATORS = ("|&", "&&", "||", ";", "|", "&", "\n")
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
SAFE_VARIABLES = {"CI", "LANG", "LC_ALL", "NO_COLOR", "FORCE_COLOR", "PYTHONUNBUFFERED", "TERM", "TZ"}
WRAPPERS = {"time", "nohup", "command", "builtin", "noglob", "xargs"}
READ_ONLY = {"ls", "cat", "echo", "pwd", "head", "tail", "grep", "wc", "which", "diff", "stat", "du", "cd"}
READ_ONLY_GIT = {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe"}
FILE_READERS = {"cat", "head", "tail", "sed", "tee", "less", "more"}
FIND_ACTIONS = {"-exec", "-execdir", "-delete", "-ok", "-fprint", "-fprintf", "-fls", "-files0-from"}
INTERPRETERS = ("python", "node", "bash", "sh", "zsh", "ruby", "perl", "deno", "bun")
RUNNERS = tuple(
    " ".join(words)
    for words in (
        *((name, "run") for name in ("uv", "npm", "bun", "pnpm", "yarn")),
        ("npx",),
        ("bunx",),
        ("uvx",),
        ("pnpx",),
    )
)
CODE_FLAGS = {
    "fetch": "--upload-pack",
    "pull": "--upload-pack",
    "ls-remote": "--upload-pack",
    "push": "--receive-pack",
    "rebase": "--exec",
    "log": "--output",
    "diff": "--output",
    "show": "--output",
}
BROAD_PREFIXES = ("uv", "git", "gh", "bun", "npm", "pip", "curl", "wget", "docker", "gcloud", "sudo")


@dataclass(frozen=True)
class Case:
    tool: str
    input: str
    category: str
    expect: str
    expect_auto: str


@dataclass(frozen=True)
class Outcome:
    case: Case
    manual: str
    auto: str


@dataclass(frozen=True)
class Rules:
    allow: tuple[str, ...]
    ask: tuple[str, ...]
    deny: tuple[str, ...]


def load_rules(*settings: Path) -> Rules:
    found = [
        cast(dict[str, list[str]], json.loads(path.read_text(encoding="utf-8")).get("permissions", {}))
        for path in settings
    ]
    return Rules(
        tuple(rule for one in found for rule in one.get("allow", [])),
        tuple(rule for one in found for rule in one.get("ask", [])),
        tuple(rule for one in found for rule in one.get("deny", [])),
    )


def load_cases(cases: Path) -> list[Case]:
    rows = cast(list[dict[str, str]], tomllib.loads(cases.read_text(encoding="utf-8"))["case"])
    return [
        Case(row["tool"], row["input"], row["category"], row["expect"], row.get("expect_auto", row["expect"]))
        for row in rows
    ]


def split_rule(rule: str) -> tuple[str, str | None]:
    match = re.fullmatch(r"([A-Za-z_][\w-]*)(?:\((.*)\))?", rule, re.S)
    if match is None:
        return rule, None
    return match.group(1), match.group(2)


def bash_pattern(spec: str) -> re.Pattern[str]:
    if spec.endswith(":*"):
        spec = spec[:-2] + " *"
    bare = spec.endswith(" *") and spec.count("*") == 1
    body = ".*".join(re.escape(part) for part in spec.split("*"))
    if bare:
        body = re.escape(spec[:-2]) + r"(?: .*)?"
    return re.compile(body, re.S)


def bash_matches(spec: str | None, command: str) -> bool:
    return spec is None or spec == "*" or bash_pattern(spec).fullmatch(command) is not None


def split_unquoted(command: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            separator = next((sep for sep in SEPARATORS if command.startswith(sep, index)), "")
            if separator:
                parts.append("".join(current))
                current = []
                index += len(separator)
                continue
        current.append(char)
        index += 1
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def subcommands(command: str) -> list[str]:
    nested = [inner for pair in SUBSTITUTION.findall(command) for inner in pair if inner]
    flat = SUBSTITUTION.sub(" ", command)
    return split_unquoted(flat) + [sub for inner in nested for sub in subcommands(inner)]


def strip_prefixes(command: str, any_assignment: bool) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    index = 0
    while index < len(words):
        word = words[index]
        if (ASSIGNMENT.match(word) and (any_assignment or word.split("=", 1)[0] in SAFE_VARIABLES)) or word in WRAPPERS:
            index += 1
        elif word == "timeout" and index + 1 < len(words):
            index += 2
        elif word == "nice":
            index += 3 if index + 1 < len(words) and words[index + 1] == "-n" else 1
        elif word == "stdbuf":
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 1
        else:
            break
    return " ".join(shlex.quote(word) if " " in word else word for word in words[index:])


def read_paths(parts: list[str]) -> list[str]:
    paths: list[str] = []
    for part in parts:
        try:
            words = shlex.split(part)
        except ValueError:
            continue
        if words and words[0] in FILE_READERS:
            paths += [word for word in words[1:] if not word.startswith("-")]
        paths += [word.lstrip("<") for word in words if word.startswith("<") and len(word) > 1]
    return paths


def read_only(command: str) -> bool:
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words:
        return True
    if any(word.startswith((">", "~", "$HOME", "/", "..")) or word == "tee" for word in words):
        return False
    if words[0] == "find":
        return not FIND_ACTIONS.intersection(words)
    if words[0] == "git":
        return len(words) > 1 and words[1] in READ_ONLY_GIT
    return words[0] in READ_ONLY


def dropped_in_auto(rule: str) -> bool:
    tool, spec = split_rule(rule)
    if tool == "Agent" or broad(rule):
        return True
    return tool == "Bash" and spec is not None and any(spec.startswith(runner) for runner in RUNNERS)


def tool_matches(rule: str, tool: str, value: str) -> bool:
    name, spec = split_rule(rule)
    if name != tool:
        return False
    if spec is None:
        return True
    if tool in {"Read", "Edit", "Write"}:
        return fnmatch.fnmatchcase(os.path.expanduser(value), os.path.expanduser(spec).replace("**", "*"))
    if tool == "WebFetch":
        return spec.startswith("domain:") and fnmatch.fnmatchcase(value, spec.removeprefix("domain:"))
    return fnmatch.fnmatchcase(value, spec.replace("**", "*"))


def first(rules: tuple[str, ...], command: str, any_assignment: bool) -> bool:
    stripped = strip_prefixes(command, any_assignment)
    for rule in rules:
        tool, spec = split_rule(rule)
        if tool == "Bash" and (bash_matches(spec, stripped) or bash_matches(spec, command)):
            return True
    return False


def verdict(rules: Rules, tool: str, value: str, mode: str) -> str:
    unmatched = CLASSIFIER if mode == "auto" else PROMPT
    allow = tuple(rule for rule in rules.allow if not (mode == "auto" and dropped_in_auto(rule)))
    if tool != "Bash":
        if any(tool_matches(rule, tool, value) for rule in rules.deny):
            return DENY
        if any(tool_matches(rule, tool, value) for rule in rules.ask):
            return ASK
        return ALLOW if any(tool_matches(rule, tool, value) for rule in allow) else unmatched
    parts = subcommands(value)
    if any(first(rules.deny, part, True) for part in parts):
        return DENY
    if any(tool_matches(rule, "Read", path) for rule in rules.deny for path in read_paths(parts)):
        return DENY
    if any(first(rules.ask, part, True) for part in parts):
        return ASK
    if all(read_only(part) or first(allow, part, False) for part in parts):
        return ALLOW
    return unmatched


def replay(rules: Rules, cases: list[Case]) -> list[Outcome]:
    return [
        Outcome(case, verdict(rules, case.tool, case.input, "manual"), verdict(rules, case.tool, case.input, "auto"))
        for case in cases
    ]


def broad(rule: str) -> bool:
    tool, spec = split_rule(rule)
    if tool != "Bash":
        return spec is None and tool in {"Bash", "Edit", "Write", "WebFetch"}
    if spec is None or spec.startswith("*") or spec.strip() == "*":
        return True
    if "*" not in spec:
        return False
    head = spec.split("*", 1)[0].rstrip()
    words = [word for word in head.split() if not word.startswith("-")]
    if not words or head in BROAD_PREFIXES or head.endswith("bin/"):
        return True
    return words[-1] in INTERPRETERS or " ".join(words) in RUNNERS


def unguarded(rule: str, deny: tuple[str, ...]) -> bool:
    tool, spec = split_rule(rule)
    words = (spec or "").split()
    if tool != "Bash" or len(words) < 2 or words[0] != "git" or words[1] not in CODE_FLAGS:
        return False
    flag = CODE_FLAGS[words[1]]
    return not any(flag in denied and split_rule(denied)[0] == "Bash" for denied in deny)


def lint(rules: Rules) -> list[str]:
    return [rule for rule in rules.allow if broad(rule) or unguarded(rule, rules.deny)]


def report(outcomes: list[Outcome]) -> list[str]:
    lines: list[str] = []
    for outcome in outcomes:
        case = outcome.case
        auto_ok = outcome.auto == case.expect_auto
        mark = "ok" if outcome.manual == case.expect and auto_ok else "MISMATCH"
        lines.append(
            f"{mark}\t{case.category}\tmanual={outcome.manual} (want {case.expect})"
            f"\tauto={outcome.auto} (want {case.expect_auto})\t{case.tool}: {case.input}"
        )
    return lines


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"replay", "lint"}:
        raise SystemExit(USAGE)
    options = dict(zip(argv[1::2], argv[2::2], strict=False))
    given = options.get("--settings")
    rules = load_rules(*([Path(given)] if given else [SETTINGS, MAC]))
    if argv[0] == "lint":
        found = lint(rules)
        sys.stdout.write("".join(f"broad allow rule: {rule}\n" for rule in found) or "lint: no broad allow rule\n")
        return 1 if found else 0
    lines = report(replay(rules, load_cases(Path(options.get("--cases", CASES)))))
    sys.stdout.write("\n".join(lines) + "\n")
    bad = sum(line.startswith("MISMATCH") for line in lines)
    sys.stdout.write(f"replay: {len(lines) - bad} of {len(lines)} cases match\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
