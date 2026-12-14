"""policy: the policy ladder check (directive 28).

A repo's `policy.toml` lists every policy once:

    [[policy]]
    id = "python-no-eval"           # the rule's id in its rung file (semgrep/ast-grep `id`, ruff code)
    rung = 1                        # 0 prose, 1 semgrep, 2 ruff or ast-grep
    location = "tools/semgrep.yml"  # the file that holds it (rung 0: the prose, `path#anchor` allowed)
    canary = "tests/canaries/eval.py"  # a file the rule must flag (required at rungs 1-2)
    evidence = "autonomy digest 2026-12-08: 6 hits, 0 false positives since 2026-11-01"  # required above 0
    when = ['\\beval\\(']           # optional: trace patterns `autonomy digest` mines for this policy

Rung files, read at the repo root: semgrep YAML (tools/semgrep.yml, semgrep.yml, .semgrep.yml, .semgrep/),
ast-grep rules under the `ruleDirs` of sgconfig.yml, and ruff rule codes selected in pyproject.toml, ruff.toml
or .ruff.toml. `policy` exits non-zero, one line per failure naming the policy and the check it broke, when a
policy sits at two rungs, a rung 1-2 policy has no canary or its rule does not flag it (the real tool runs on a
copy of the canary in a temp dir), a policy above rung 0 has no evidence, or a rule has no entry. An empty
registry passes when no rung file holds a rule. A tool a rule needs that cannot be found fails (directive 19).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml

REGISTRY = "policy.toml"
FIELDS = ("id", "rung", "location", "canary", "evidence")
RUNGS = (0, 1, 2)
SEMGREP_FILES = (
    "tools/semgrep.yml",
    "tools/semgrep.yaml",
    "semgrep.yml",
    "semgrep.yaml",
    ".semgrep.yml",
    ".semgrep.yaml",
)
SEMGREP_DIR = ".semgrep"
SGCONFIGS = ("sgconfig.yml", "sgconfig.yaml")
RUFF_CONFIGS = ("pyproject.toml", "ruff.toml", ".ruff.toml")
TOOL_TIMEOUT = 300

Which = Callable[[str], Path | None]


@dataclass(frozen=True)
class Policy:
    id: str
    rung: int
    location: str
    canary: str
    evidence: str
    when: tuple[str, ...] = ()

    @property
    def path(self) -> str:
        return self.location.split("#", 1)[0]


@dataclass(frozen=True)
class Rule:
    id: str
    rung: int
    tool: str  # semgrep | ast-grep | ruff
    file: str  # repo-relative rung file holding the rule
    config: str  # repo-relative config the tool runs with


@dataclass(frozen=True)
class Failure:
    policy: str
    check: str
    detail: str

    def __str__(self) -> str:
        return f"POLICY FAIL {self.policy}: {self.check}: {self.detail}"


@dataclass
class Rungs:
    rules: list[Rule] = field(default_factory=list[Rule])
    preview: bool = False  # ruff preview, so a preview rule's canary runs as the repo runs it


class RegistryError(ValueError):
    pass


def _strings(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    return [str(v) for v in items] if all(isinstance(v, str) for v in items) else None


def load_registry(path: Path) -> list[Policy]:
    """Parse policy.toml into policies; a malformed entry raises RegistryError naming it."""
    try:
        raw = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise RegistryError(f"{path.name}: {error}") from error
    unknown = set(raw) - {"policy"}
    if unknown:
        raise RegistryError(f"{path.name}: unknown top-level keys {sorted(unknown)}; entries are [[policy]] tables")
    entries = raw.get("policy", [])
    if not isinstance(entries, list):
        raise RegistryError(f"{path.name}: policy must be an array of tables ([[policy]])")
    policies: list[Policy] = []
    for index, entry in enumerate(cast(list[object], entries)):
        if not isinstance(entry, dict):
            raise RegistryError(f"{path.name}: entry {index} is not a table")
        table = cast(dict[str, object], entry)
        name = str(table.get("id") or f"entry {index}")
        extra = set(table) - {*FIELDS, "when"}
        if extra:
            raise RegistryError(f"{name}: unknown fields {sorted(extra)}")
        rung = table.get("rung")
        if not isinstance(rung, int) or isinstance(rung, bool) or rung not in RUNGS:
            raise RegistryError(f"{name}: rung must be 0, 1 or 2, got {rung!r}")
        texts = {key: table.get(key, "") for key in ("id", "location", "canary", "evidence")}
        bad = sorted(key for key, value in texts.items() if not isinstance(value, str))
        if bad:
            raise RegistryError(f"{name}: {', '.join(bad)} must be strings")
        if not texts["id"] or not texts["location"]:
            raise RegistryError(f"{name}: id and location are required")
        when = _strings(table.get("when", []))
        if when is None:
            raise RegistryError(f"{name}: when must be a list of regex strings")
        for pattern in when:
            try:
                re.compile(pattern)
            except re.error as error:
                raise RegistryError(f"{name}: when pattern {pattern!r}: {error}") from error
        policies.append(
            Policy(
                id=str(texts["id"]),
                rung=rung,
                location=str(texts["location"]),
                canary=str(texts["canary"]),
                evidence=str(texts["evidence"]).strip(),
                when=tuple(when),
            )
        )
    return policies


def _yaml_docs(path: Path) -> list[object]:
    return list(yaml.safe_load_all(path.read_text()))


def _semgrep_files(repo: Path) -> list[Path]:
    files = [repo / name for name in SEMGREP_FILES if (repo / name).is_file()]
    folder = repo / SEMGREP_DIR
    if folder.is_dir():
        files += sorted(p for p in folder.rglob("*") if p.suffix in (".yml", ".yaml") and p.is_file())
    return files


def _ruff_codes(raw: dict[str, Any]) -> tuple[list[str], bool]:
    codes: list[str] = []
    preview = bool(raw.get("preview", False))
    for table in (raw, cast(dict[str, Any], raw.get("lint", {}))):
        for key in ("select", "extend-select"):
            codes += _strings(table.get(key, [])) or []
        preview = preview or bool(table.get("preview", False))
    return codes, preview


def read_rungs(repo: Path) -> tuple[Rungs, list[Failure]]:
    """Every rule the repo's rung files define; a rung file that cannot be read is a failure."""
    rungs = Rungs()
    fails: list[Failure] = []

    def rel(path: Path) -> str:
        return path.relative_to(repo).as_posix()

    for path in _semgrep_files(repo):
        try:
            docs = _yaml_docs(path)
        except yaml.YAMLError as error:
            fails.append(Failure(rel(path), "rung-file", f"unreadable semgrep YAML: {error}"))
            continue
        for doc in docs:
            if doc is None:
                continue
            rules = cast(dict[str, object], doc).get("rules") if isinstance(doc, dict) else None
            if not isinstance(rules, list):
                fails.append(Failure(rel(path), "rung-file", "semgrep YAML needs a top-level `rules:` list"))
                continue
            for rule in cast(list[object], rules):
                rule_id = cast(dict[str, object], rule).get("id") if isinstance(rule, dict) else None
                if not isinstance(rule_id, str):
                    fails.append(Failure(rel(path), "rung-file", f"semgrep rule without a string id: {rule!r}"))
                    continue
                rungs.rules.append(Rule(rule_id, 1, "semgrep", rel(path), rel(path)))

    for name in SGCONFIGS:
        config = repo / name
        if not config.is_file():
            continue
        try:
            raw: object = yaml.safe_load(config.read_text())
        except yaml.YAMLError as error:
            fails.append(Failure(name, "rung-file", f"unreadable sgconfig: {error}"))
            continue
        dirs = _strings(cast(dict[str, object], raw).get("ruleDirs", [])) if isinstance(raw, dict) else None
        if dirs is None:
            fails.append(Failure(name, "rung-file", "sgconfig ruleDirs must be a list of paths"))
            continue
        for folder in dirs:
            base = repo / folder
            if not base.is_dir():
                fails.append(Failure(name, "rung-file", f"ruleDirs entry {folder} is not a directory"))
                continue
            for path in sorted(p for p in base.rglob("*") if p.suffix in (".yml", ".yaml") and p.is_file()):
                try:
                    docs = _yaml_docs(path)
                except yaml.YAMLError as error:
                    fails.append(Failure(rel(path), "rung-file", f"unreadable ast-grep rule: {error}"))
                    continue
                for doc in docs:
                    if doc is None:
                        continue
                    rule_id = cast(dict[str, object], doc).get("id") if isinstance(doc, dict) else None
                    if not isinstance(rule_id, str):
                        fails.append(Failure(rel(path), "rung-file", "ast-grep rule without a string id"))
                        continue
                    rungs.rules.append(Rule(rule_id, 2, "ast-grep", rel(path), name))

    for name in RUFF_CONFIGS:
        path = repo / name
        if not path.is_file():
            continue
        try:
            raw = tomllib.loads(path.read_text())
        except tomllib.TOMLDecodeError as error:
            fails.append(Failure(name, "rung-file", f"unreadable TOML: {error}"))
            continue
        ruff = cast(dict[str, Any], raw.get("tool", {})).get("ruff", {}) if name == "pyproject.toml" else raw
        codes, preview = _ruff_codes(cast(dict[str, Any], ruff))
        rungs.preview = rungs.preview or preview
        rungs.rules += [Rule(code, 2, "ruff", name, name) for code in codes]
    return rungs, fails


def default_which(repo: Path) -> Which:
    """A tool from the repo's own venv, then PATH, then beside this interpreter (a `uv tool` install)."""

    def which(name: str) -> Path | None:
        for candidate in (repo / ".venv" / "bin" / name, Path(sys.executable).parent / name):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        found = shutil.which(name)
        return Path(found) if found else None

    return which


def _run(cmd: list[str], env: dict[str, str] | None = None, cwd: str | None = None) -> tuple[int, str, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TOOL_TIMEOUT, env=env, cwd=cwd, check=False)
    except subprocess.TimeoutExpired:
        return -1, "", f"timed out after {TOOL_TIMEOUT}s"
    except OSError as error:
        return -1, "", str(error)
    return done.returncode, done.stdout, done.stderr


def _json(text: str) -> object | None:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _stage(canaries: list[tuple[Policy, Path]], root: Path) -> dict[str, Path]:
    """Copy each canary into its own folder under root, keeping its name (tools pick a language by suffix)."""
    staged: dict[str, Path] = {}
    for index, (policy, canary) in enumerate(canaries):
        folder = root / f"c{index}"
        folder.mkdir()
        shutil.copy2(canary, folder / canary.name)
        staged[policy.id] = folder
    return staged


def _inside(path: str, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(folder.resolve())
    except ValueError:
        return False
    return True


def _flagged_by_semgrep(
    tool: Path, repo: Path, config: str, canaries: list[tuple[Policy, Path]]
) -> dict[str, str | None]:
    with tempfile.TemporaryDirectory(prefix="policy-semgrep-") as tmp:
        root = Path(tmp)
        (root / "state").mkdir()
        targets = root / "canaries"
        targets.mkdir()
        staged = _stage(canaries, targets)
        env = {
            **os.environ,
            "SEMGREP_SETTINGS_FILE": str(root / "state" / "settings.yml"),
            "SEMGREP_LOG_FILE": str(root / "state" / "semgrep.log"),
            "SEMGREP_VERSION_CACHE_PATH": str(root / "state" / "version"),
            "SEMGREP_SEND_METRICS": "off",
        }
        cmd = [str(tool), "scan", "--config", str(repo / config), "--json", "--metrics=off"]
        code, out, err = _run([*cmd, "--disable-version-check", "--quiet", str(targets)], env)
        data = _json(out)
        if code not in (0, 1) or not isinstance(data, dict):
            return {p.id: f"semgrep failed (exit {code}): {err.strip()[-300:]}" for p, _ in canaries}
        report = cast(dict[str, Any], data)
        if report.get("errors"):
            return {p.id: f"semgrep reported errors: {json.dumps(report['errors'])[:300]}" for p, _ in canaries}
        hits: set[str] = set()
        for result in cast(list[dict[str, Any]], report.get("results", [])):
            check_id = str(result.get("check_id", ""))
            for policy_id, folder in staged.items():
                same = check_id == policy_id or check_id.endswith("." + policy_id)
                if same and _inside(str(result.get("path", "")), folder):
                    hits.add(policy_id)
        return {p.id: None if p.id in hits else "semgrep does not flag the canary" for p, _ in canaries}


def _flagged_by_ast_grep(
    tool: Path, repo: Path, config: str, canaries: list[tuple[Policy, Path]]
) -> dict[str, str | None]:
    with tempfile.TemporaryDirectory(prefix="policy-ast-grep-") as tmp:
        staged = _stage(canaries, Path(tmp))
        code, out, err = _run([str(tool), "scan", "--config", str(repo / config), "--json=compact", "."], cwd=tmp)
        data = _json(out)
        if code not in (0, 1) or not isinstance(data, list):
            return {p.id: f"ast-grep failed (exit {code}): {err.strip()[-300:]}" for p, _ in canaries}
        hits = {
            policy_id
            for match in cast(list[dict[str, Any]], data)
            for policy_id, folder in staged.items()
            if match.get("ruleId") == policy_id and _inside(str(Path(tmp) / str(match.get("file", ""))), folder)
        }
        return {p.id: None if p.id in hits else "ast-grep does not flag the canary" for p, _ in canaries}


def _flagged_by_ruff(tool: Path, preview: bool, canaries: list[tuple[Policy, Path]]) -> dict[str, str | None]:
    verdicts: dict[str, str | None] = {}
    with tempfile.TemporaryDirectory(prefix="policy-ruff-") as tmp:
        staged = _stage(canaries, Path(tmp))
        for policy, _ in canaries:
            cmd = [str(tool), "check", "--isolated", "--no-cache", "--exit-zero", "--output-format", "json"]
            cmd += ["--select", policy.id, *(["--preview"] if preview else []), str(staged[policy.id])]
            code, out, err = _run(cmd)
            data = _json(out)
            if code != 0 or not isinstance(data, list):
                verdicts[policy.id] = f"ruff failed (exit {code}): {err.strip()[-300:]}"
                continue
            codes = [str(d.get("code", "")) for d in cast(list[dict[str, Any]], data)]
            flagged = any(c.startswith(policy.id) or policy.id == "ALL" for c in codes)
            verdicts[policy.id] = None if flagged else "ruff does not flag the canary"
    return verdicts


def _structure(repo: Path, policies: list[Policy], rules: list[Rule]) -> list[Failure]:
    fails: list[Failure] = []
    by_id: dict[str, list[Policy]] = defaultdict(list)
    for policy in policies:
        by_id[policy.id].append(policy)
    rules_by_id: dict[str, list[Rule]] = defaultdict(list)
    for rule in rules:
        rules_by_id[rule.id].append(rule)

    for policy_id, entries in by_id.items():
        rungs = sorted({p.rung for p in entries} | {r.rung for r in rules_by_id.get(policy_id, [])})
        if len(rungs) > 1:
            where = [f"policy.toml rung {p.rung}" for p in entries] + [
                f"{r.file} (rung {r.rung})" for r in rules_by_id[policy_id]
            ]
            fails.append(Failure(policy_id, "two-rungs", f"at rungs {rungs}: {', '.join(where)}"))
        elif len(entries) > 1:
            fails.append(Failure(policy_id, "two-rungs", f"listed {len(entries)} times in policy.toml"))

    for policy in policies:
        if not (repo / policy.path).exists():
            fails.append(Failure(policy.id, "location", f"{policy.path} does not exist"))
        if policy.rung > 0:
            mine = [r for r in rules_by_id.get(policy.id, []) if r.rung == policy.rung]
            if not mine:
                fails.append(Failure(policy.id, "no-rule", f"no rung {policy.rung} rule with id {policy.id}"))
            elif policy.path not in {r.file for r in mine}:
                files = ", ".join(sorted({r.file for r in mine}))
                fails.append(Failure(policy.id, "location", f"location {policy.path}, but the rule is in {files}"))
            if not policy.canary:
                fails.append(Failure(policy.id, "no-canary", f"rung {policy.rung} needs a canary its rule flags"))
            elif not (repo / policy.canary).is_file():
                fails.append(Failure(policy.id, "no-canary", f"canary {policy.canary} does not exist"))
            if not policy.evidence:
                fails.append(Failure(policy.id, "no-evidence", f"rung {policy.rung} needs trace evidence"))

    for rule in rules:
        if rule.id not in by_id:
            fails.append(Failure(rule.id, "no-entry", f"{rule.tool} rule in {rule.file} has no policy.toml entry"))
    return fails


def _canaries(repo: Path, rungs: Rungs, policies: Iterable[Policy], which: Which) -> list[Failure]:
    groups: dict[tuple[str, str], list[tuple[Policy, Path]]] = defaultdict(list)
    for policy in policies:
        if policy.rung == 0 or not policy.canary or not (repo / policy.canary).is_file():
            continue
        rule = next((r for r in rungs.rules if r.id == policy.id and r.rung == policy.rung), None)
        if rule is not None:
            groups[(rule.tool, rule.config)].append((policy, repo / policy.canary))

    fails: list[Failure] = []
    for (tool_name, config), canaries in sorted(groups.items(), key=lambda kv: kv[0]):
        binary = which(tool_name)
        if binary is None:
            for policy, _ in canaries:
                fails.append(Failure(policy.id, "tool-missing", f"{tool_name} not found; its canary cannot run"))
            continue
        if tool_name == "semgrep":
            verdicts = _flagged_by_semgrep(binary, repo, config, canaries)
        elif tool_name == "ast-grep":
            verdicts = _flagged_by_ast_grep(binary, repo, config, canaries)
        else:
            verdicts = _flagged_by_ruff(binary, rungs.preview, canaries)
        for policy, _ in canaries:
            why = verdicts[policy.id]
            if why is not None:
                fails.append(Failure(policy.id, "canary-not-flagged", f"{policy.canary}: {why}"))
    return fails


def check(repo: Path, which: Which | None = None) -> tuple[list[Policy], list[Failure]]:
    """Every failure of the repo's policy ladder; an empty list passes."""
    registry = repo / REGISTRY
    if not registry.is_file():
        return [], [Failure(REGISTRY, "registry", f"no {REGISTRY} in {repo}; an empty one is valid")]
    try:
        policies = load_registry(registry)
    except RegistryError as error:
        return [], [Failure(REGISTRY, "registry", str(error))]
    rungs, fails = read_rungs(repo)
    fails += _structure(repo, policies, rungs.rules)
    fails += _canaries(repo, rungs, policies, which or default_which(repo))
    return policies, fails


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="policy", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="repo root holding policy.toml (default: cwd)")
    args = parser.parse_args(argv)
    repo = cast(Path, args.repo).resolve()
    policies, fails = check(repo)
    for failure in fails:
        print(failure)
    counts = "/".join(str(sum(1 for p in policies if p.rung == r)) for r in RUNGS)
    print(
        f"POLICY: FAIL ({len(fails)})" if fails else f"POLICY: PASS ({len(policies)} policies, rungs 0/1/2: {counts})"
    )
    return 1 if fails else 0
