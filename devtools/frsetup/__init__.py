"""frsetup: the deterministic setup of one FR's run, with no model call.

    frsetup contract FR<n>        everything the run needs is there; prints the run's /goal line only when it is
    frsetup eval FR<n>            the FR's setup eval, then its outcome eval
    frsetup probe FR<n> <check>   one check alone, for the setup eval

The FR folder is PRODUCT/FR-<n>/ or evals/fr<n>/. It holds FR_<n>_CONTRACT.toml, whose signed_off names who signed
the FR off in its workshop and when, and FR_<n>_SETUP_EVAL.py. The repo
root holds run-policy.toml, which AGENTS.md names. Every check fails closed: a missing file or key, an unknown key or
a probe that cannot run is a failure, and every failure is reported.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from frsetup import replay
from toolversion import banner

GAR = "https://us-west1-python.pkg.dev/djdk-inc/python/simple"
POLICY = "run-policy.toml"
DECISIONS = (
    "keep-going",
    "scope-order",
    "cleanup",
    "security-fix",
    "settings-toolchain",
    "scheduled-work",
    "fr-bookkeeping",
    "design-talk",
)
SECRET = re.compile(r"^[A-Za-z0-9_-]+$")
ADDRESS = re.compile(r"\S+@\S+")
FR = re.compile(r"^FR-?([1-9][0-9]*)$")
KEYS = {"index", "outcome_eval", "secrets", "sign_ins", "exports", "devices", "commands", "signed_off"}
OPTIONAL = {"why_not_gar"}
CHECKS = ("policy", "wheels", "secrets", "sign_ins", "exports", "devices", "replay")


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Probe:
    name: str
    check: tuple[str, ...]


@dataclass(frozen=True)
class Contract:
    number: int
    folder: Path
    index: str
    why_not_gar: str
    outcome_eval: tuple[tuple[str, ...], ...]
    secrets: tuple[str, ...]
    sign_ins: tuple[Probe, ...]
    exports: tuple[str, ...]
    devices: tuple[Probe, ...]
    commands: tuple[str, ...]

    @property
    def setup_eval(self) -> Path:
        return self.folder / f"FR_{self.number}_SETUP_EVAL.py"


def strings(value: object, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in cast(list[object], value)):
        raise Refused(f"{key} is a list of non-empty strings")
    return tuple(cast(list[str], value))


def probes(value: object, key: str) -> tuple[Probe, ...]:
    if not isinstance(value, list):
        raise Refused(f"{key} is a list of {{name, check}}")
    found: list[Probe] = []
    for row in cast(list[object], value):
        if not isinstance(row, dict) or set(cast(dict[str, object], row)) != {"name", "check"}:
            raise Refused(f"each of {key} is exactly name and check")
        entry = cast(dict[str, object], row)
        check = strings(entry["check"], f"{key}.check")
        if not check:
            raise Refused(f"{key}.check is a command")
        found.append(Probe(str(entry["name"]), check))
    return tuple(found)


def load(root: Path, fr: str) -> Contract:
    named = FR.match(fr)
    if not named:
        raise Refused(f"{fr} is not FR<n>")
    number = int(named.group(1))
    file = f"FR_{number}_CONTRACT.toml"
    folders = [root / "PRODUCT" / f"FR-{number}", root / "evals" / f"fr{number}"]
    found = [folder for folder in folders if (folder / file).is_file()]
    if len(found) != 1:
        raise Refused(f"want exactly one {file} in PRODUCT/FR-{number}/ or evals/fr{number}/, found {len(found)}")
    data: dict[str, object] = tomllib.loads((found[0] / file).read_text(encoding="utf-8"))
    if missing := sorted(KEYS - set(data)):
        raise Refused(f"{file} lacks {', '.join(missing)}")
    if unknown := sorted(set(data) - KEYS - OPTIONAL):
        raise Refused(f"{file} has unknown keys {', '.join(unknown)}")
    if not str(data["signed_off"]).strip():
        raise Refused(f"{file} signed_off is empty: the FR is workshopped with DK before setup starts")
    index = str(data["index"]).rstrip("/")
    why = str(data.get("why_not_gar", "")).strip()
    if (index != GAR) != bool(why):
        raise Refused(f"why_not_gar is given exactly when index is not {GAR}")
    evals = data["outcome_eval"]
    if not isinstance(evals, list) or not evals:
        raise Refused("outcome_eval is a non-empty list of commands")
    commands = strings(data["commands"], "commands")
    if not commands:
        raise Refused("commands lists what the run will run")
    secrets = strings(data["secrets"], "secrets")
    if bad := [name for name in secrets if not SECRET.match(name)]:
        raise Refused(f"not a Secret Manager name: {', '.join(bad)}")
    return Contract(
        number,
        found[0],
        index,
        why,
        tuple(strings(command, "outcome_eval") for command in cast(list[object], evals)),
        secrets,
        probes(data["sign_ins"], "sign_ins"),
        strings(data["exports"], "exports"),
        probes(data["devices"], "devices"),
        commands,
    )


def quiet(argv: Sequence[str], cwd: Path, env: Mapping[str, str] | None = None) -> str:
    """Exit status only: stdout is discarded unread, because a probe's output may be a credential."""
    try:
        done = subprocess.run(
            argv,
            check=False,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"cannot run {argv[0]}: {type(error).__name__}"
    if done.returncode == 0:
        return ""
    lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
    last = ADDRESS.sub("<address>", lines[-1])[:200] if lines else "no message"
    return f"{argv[0]} exit {done.returncode}: {last}"


def policy_denied(root: Path) -> list[str]:
    path = root / POLICY
    if not path.is_file():
        raise Refused(f"no {POLICY}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    land = cast(dict[str, object], data.get("land", {}))
    decisions = cast(dict[str, object], data.get("decisions", {}))
    if land.get("when") != "green" or land.get("ask") is not False:
        raise Refused(f'{POLICY} [land] must say when = "green" and ask = false')
    if decisions.get("take") != "default" or decisions.get("ask") is not False:
        raise Refused(f'{POLICY} [decisions] must say take = "default" and ask = false')
    answered = {str(row.get("id")) for row in policy_decisions(data) if row.get("answer")}
    missing = [d for d in DECISIONS if d not in answered]
    if missing:
        raise Refused(f"{POLICY} gives no answer for decision(s): {', '.join(missing)}")
    denied = cast(list[dict[str, str]], data.get("denied", []))
    if not denied or not all(row.get("what") and row.get("command") for row in denied):
        raise Refused(f"{POLICY} lists what is denied: [[denied]] with what and command")
    return [row["command"] for row in denied]


def policy_decisions(data: Mapping[str, object]) -> list[dict[str, str]]:
    return cast(list[dict[str, str]], data.get("decision", []))


def decision_lines(root: Path) -> list[str]:
    data = tomllib.loads((root / POLICY).read_text(encoding="utf-8"))
    return [f"decision {row['id']}: {row['answer']}" for row in policy_decisions(data)]


def check_policy(root: Path, contract: Contract) -> list[str]:
    policy_denied(root)
    agents = root / "AGENTS.md"
    if not agents.is_file() or POLICY not in agents.read_text(encoding="utf-8"):
        return [f"AGENTS.md does not point to {POLICY}"]
    return []


def lock_problems(root: Path, index: str) -> list[str]:
    lock = root / "uv.lock"
    if not lock.is_file():
        return ["no uv.lock"]
    elsewhere: dict[str, list[str]] = {}
    for package in tomllib.loads(lock.read_text(encoding="utf-8")).get("package", []):
        source = cast(dict[str, str], package["source"])
        registry = source.get("registry", "").rstrip("/")
        if registry == index or source.get("editable") == "." or source.get("virtual") == ".":
            continue
        elsewhere.setdefault(registry or next(iter(source), "nowhere"), []).append(str(package["name"]))
    return [
        f"uv.lock takes {len(names)} packages from {where}, not {index}: {', '.join(names[:5])}"
        for where, names in sorted(elsewhere.items())
    ]


SYNC = ("uv", "sync", "--locked", "--all-groups", "--all-extras")


RUNNER = Path(__file__).resolve().parent / "runner.py"
KEYRING = ("--keyring-provider", "subprocess")


def inspect_sync() -> list[str]:
    return ["uv", "sync", "--locked", "--script", str(RUNNER), *KEYRING]


def inspect_run(*args: str) -> list[str]:
    return ["uv", "run", "--locked", *KEYRING, "--script", str(RUNNER), *args]


def fresh_env(root: Path, scratch: str) -> dict[str, str]:
    """A new, empty environment on the repo's own Python: syncing it takes every wheel from the index or the cache."""
    python = (root / ".venv" / "bin" / "python").resolve()
    return {**os.environ, "UV_PROJECT_ENVIRONMENT": str(Path(scratch) / "venv"), "UV_PYTHON": str(python)}


def prefetch(root: Path) -> list[str]:
    """Syncs an empty environment: syncing .venv downloads nothing it already holds, even once the cache lost it."""
    with tempfile.TemporaryDirectory(prefix="frsetup-") as scratch:
        runs = ((SYNC, fresh_env(root, scratch)), (inspect_sync(), None))
        return [p for command, env in runs if (p := quiet(command, root, env))]


def check_wheels(root: Path, contract: Contract) -> list[str]:
    """Offline proof: a new, empty environment builds from the cache alone, on the repo's own Python."""
    problems = lock_problems(root, contract.index)
    python = root / ".venv" / "bin" / "python"
    if not python.exists():
        return [*problems, "no .venv: the prefetch did not run"]
    with tempfile.TemporaryDirectory(prefix="frsetup-") as scratch:
        offline = {**os.environ, "UV_OFFLINE": "1"}
        fresh = {**fresh_env(root, scratch), "UV_OFFLINE": "1"}
        for what, command, env in (("uv sync", list(SYNC), fresh), ("inspect-ai sync", inspect_sync(), offline)):
            done = subprocess.run(command, check=False, cwd=root, env=env, capture_output=True, text=True)
            if done.returncode:
                problems.append(f"offline {what} fails: {done.stderr.strip()[-300:]}")
    return problems


def secret_read(name: str) -> list[str]:
    if shutil.which("secrets"):
        return ["secrets", "get", name]
    return ["gcloud", "secrets", "versions", "access", "latest", f"--secret={name}", "--project=djdk-inc"]


def check_secrets(root: Path, contract: Contract) -> list[str]:
    return [f"secret {name}: {p}" for name in contract.secrets if (p := quiet(secret_read(name), root))]


def check_sign_ins(root: Path, contract: Contract) -> list[str]:
    return [f"sign-in {probe.name}: {p}" for probe in contract.sign_ins if (p := quiet(probe.check, root))]


def check_devices(root: Path, contract: Contract) -> list[str]:
    return [f"device {probe.name}: {p}" for probe in contract.devices if (p := quiet(probe.check, root))]


def unreadable(path: Path) -> str:
    try:
        if path.is_dir():
            with os.scandir(path) as entries:
                return "" if next(entries, None) else "empty directory"
        with path.open("rb") as handle:
            return "" if handle.read(1) else "empty file"
    except OSError as error:
        return type(error).__name__


def check_exports(root: Path, contract: Contract) -> list[str]:
    return [
        f"export {name}: {p}"
        for name in contract.exports
        if (p := unreadable(root / Path(os.path.expandvars(name)).expanduser()))
    ]


def settings_files(root: Path) -> list[Path]:
    project = root / ".claude" / "settings.json"
    if not project.is_file():
        raise Refused(f"no {project.relative_to(root)}: run the repo's setup first")
    others = [root / ".claude" / "settings.local.json", Path.home() / ".claude" / "settings.json"]
    return [project, *(path for path in others if path.is_file())]


def check_replay(root: Path, contract: Contract) -> list[str]:
    loaded = [replay.load_rules(path) for path in settings_files(root)]
    rules = replay.Rules(
        tuple(rule for one in loaded for rule in one.allow),
        tuple(rule for one in loaded for rule in one.ask),
        tuple(rule for one in loaded for rule in one.deny),
    )
    problems = [
        f"would {found}, not run unprompted: {command}"
        for command in contract.commands
        if (found := replay.verdict(rules, "Bash", command, "manual")) != replay.ALLOW
    ]
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return problems
    return problems + [
        f"{POLICY} calls this denied but the settings {found} it: {command}"
        for command in policy_denied(root)
        if (found := replay.verdict(rules, "Bash", command, "manual")) != replay.DENY
    ]


CHECKERS: Mapping[str, Callable[[Path, Contract], list[str]]] = {
    "policy": check_policy,
    "wheels": check_wheels,
    "secrets": check_secrets,
    "sign_ins": check_sign_ins,
    "exports": check_exports,
    "devices": check_devices,
    "replay": check_replay,
}


def checked(name: str, root: Path, contract: Contract) -> list[str]:
    try:
        return CHECKERS[name](root, contract)
    except (Refused, OSError, ValueError, KeyError) as error:
        return [f"{type(error).__name__}: {error}"]


def declared(name: str, contract: Contract) -> str:
    counts = {
        "secrets": len(contract.secrets),
        "sign_ins": len(contract.sign_ins),
        "exports": len(contract.exports),
        "devices": len(contract.devices),
        "replay": len(contract.commands),
    }
    return f" ({counts[name]} declared)" if name in counts else ""


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def report(name: str, problems: list[str]) -> int:
    say(f"{'FAIL' if problems else 'PASS'} {name}")
    for problem in problems:
        say(f"     {problem}")
    return len(problems)


def setup_command(root: Path) -> list[str]:
    if (root / "setup.sh").is_file():
        return ["bash", "setup.sh"]
    justfile = root / "justfile"
    if justfile.is_file() and re.search(r"^setup:", justfile.read_text(encoding="utf-8"), re.MULTILINE):
        return ["just", "setup"]
    raise Refused("no setup.sh and no just setup")


def run_contract(root: Path, contract: Contract) -> int:
    fr = f"FR{contract.number}"
    command = setup_command(root)
    failed = report(f"setup: {' '.join(command)}", [p for p in [quiet(command, root)] if p])
    failed += report("prefetch: uv sync --locked", prefetch(root))
    if contract.why_not_gar:
        say(f"NOTE wheels are NOT from Artifact Registry but {contract.index}: {contract.why_not_gar}")
    for name in CHECKS:
        failed += report(name + declared(name, contract), checked(name, root, contract))
    failed += report("setup eval present", [] if contract.setup_eval.is_file() else [f"no {contract.setup_eval.name}"])
    if failed:
        say(f"contract {fr}: RED, {failed} problem(s)")
        return 1
    say(f"contract {fr}: green")
    for line in decision_lines(root):
        say(line)
    say(f"/goal loop until `just eval {fr}` passes, then land")
    return 0


def run_eval(root: Path, contract: Contract) -> int:
    env = {**os.environ, "UV_OFFLINE": "1"}
    failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="frsetup-") as logs:
        if subprocess.run(inspect_run(str(contract.setup_eval), logs), check=False, cwd=root, env=env).returncode:
            failed.append("setup eval")
    for command in contract.outcome_eval:
        say(f"outcome eval: {' '.join(command)}")
        if subprocess.run(command, check=False, cwd=root, env=env).returncode:
            failed.append(" ".join(command))
    say(f"eval FR{contract.number}: {'RED: ' + '; '.join(failed) if failed else 'PASS'}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frsetup", description="Deterministic setup of one FR's run.")
    parser.add_argument("--version", action="version", version=banner("frsetup"))
    parser.add_argument("command", choices=["contract", "eval", "probe"])
    parser.add_argument("fr")
    parser.add_argument("check", nargs="?", choices=CHECKS)
    options = parser.parse_args(argv)
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], check=False, capture_output=True, text=True)
    if top.returncode:
        say("frsetup: not in a git checkout")
        return 1
    root = Path(top.stdout.strip())
    try:
        contract = load(root, options.fr)
        if options.command == "probe":
            if options.check is None:
                parser.error("probe names a check")
            return 1 if report(options.check, checked(options.check, root, contract)) else 0
        return run_contract(root, contract) if options.command == "contract" else run_eval(root, contract)
    except (Refused, OSError, tomllib.TOMLDecodeError) as error:
        say(f"frsetup: {error}")
        return 1
