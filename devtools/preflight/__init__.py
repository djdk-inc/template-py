"""preflight: a session proves its access before it works (directive 35).

Run at session start by each repo's SessionStart hook, and by the cloud environment's setup script. It reads the
repo's optional preflight.toml and prints one line per check, then one verdict line. It never calls a model, never
reads a secret's value, and exits non-zero when any check is red, so the session reports the missing access instead
of starting work that cannot land.

    repos = ["djdk-inc/template-py"]     # repos read and pushed besides this checkout's origin
    deps = true                          # uv.lock / bun.lock installed and current (default true)

    [tools]                              # each tool on PATH, at least this version
    uv = "0.9"

    [[secret]]                           # a secret the work needs, checked present and working, value never read
    name = "drive"
    probe = "https://www.googleapis.com/drive/v3/about?fields=user"   # 200 here means the environment's
                                                                       # network secret is injected and accepted
    env = "STYLIST_DRIVE_SA_KEY"         # or: present in this variable
    fallback = "stylist-data-sa-key"     # or: stored in Secret Manager (project below), metadata only
    optional = true                      # red prints `warn` and does not fail the verdict: only some work needs it

    [gcloud]
    project = "djdk-inc"

Checks: git-origin (this checkout has a GitHub origin), git-trunk (origin/HEAD names the trunk, which the gates read),
git-history (the clone is not shallow), git-read (ls-remote), git-push (the push
endpoint answers 200 for this session's credentials; nothing is pushed and no hook runs), github-api (the repo's
push permission through gh, never `gh auth status`, which calls a working proxied token invalid), tool, deps, secret,
setup (a tool the setup script refused because its download failed its sha256 check, read from
$PREFLIGHT_STATE/setup-failures, default /var/lib/preflight; and the dev tools, red when the commit the setup
script installed, $PREFLIGHT_STATE/devtools-commit, differs from template-py's devtools/preflight.toml [devtools] commit).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

CONFIG = "preflight.toml"
DIRECTIVE = "directive 35"
TIMEOUT = 30
CONNECT = "https://claude.ai/connect-github"
SETUP = "install it in the environment's setup script"
Runner = Callable[[list[str], Path], tuple[int, str]]
Which = Callable[[str], str | None]


@dataclass(frozen=True)
class Result:
    check: str
    target: str
    ok: bool
    detail: str = ""
    required: bool = True

    @property
    def blocks(self) -> bool:
        return not self.ok and self.required

    def line(self) -> str:
        mark = "ok  " if self.ok else ("FAIL" if self.required else "warn")
        head = f"preflight {mark} {self.check} {self.target}"
        return f"{head}: {self.detail}" if self.detail else head


def run(args: list[str], cwd: Path) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 124, str(error)
    return done.returncode, (done.stdout + done.stderr).strip()


def last(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200] if lines else "no output"


def github_reason(repo: str, output: str) -> str:
    unattached = ("not enabled for this session", "could not read Username", "unable to get password")
    if any(sign in output for sign in unattached):
        return (
            f"this session was not given {repo} (or it does not exist); start the session or run with {repo} attached "
            "(a project task, or an environment whose Repositories list names it; directive 36), or call add_repo with access push"
        )
    if "SSL certificate problem" in output or "certificate verify failed" in output:
        return (
            f"TLS to github.com failed for {repo}; the shell lacks the session's proxy CA settings "
            "(see ~/.ccr/README.md), so run preflight from the session's own shell"
        )
    if "Bad credentials" in output or "HTTP 401" in output:
        return f"the GitHub token is invalid or expired; reconnect GitHub at {CONNECT}"
    if "Repository not found" in output or "HTTP 404" in output:
        return f"{repo} does not exist or this GitHub account cannot see it"
    if "HTTP 000" in output:
        return f"github.com did not answer for {repo}; check the session's network access"
    if "denied" in output.lower() or "HTTP 403" in output:
        return f"GitHub refused access to {repo} ({last(output)}); install the Claude GitHub App on it or attach it"
    return last(output)


def origin(root: Path, runner: Runner) -> str | None:
    code, url = runner(["git", "remote", "get-url", "origin"], root)
    if code != 0:
        return None
    found = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url.strip())
    return found.group(1) if found else None


def check_repo(repo: str, root: Path, runner: Runner, which: Which) -> list[Result]:
    url = f"https://github.com/{repo}"
    code, out = runner(["git", "ls-remote", "--exit-code", url, "HEAD"], root)
    read = Result("git-read", repo, code == 0, "" if code == 0 else github_reason(repo, out))
    results = [read]
    if read.ok:
        status = http_status(f"{url}.git/info/refs?service=git-receive-pack", root, runner)
        pushable = status == "200"
        detail = "" if pushable else github_reason(repo, f"git push answered HTTP {status}")
        results.append(Result("git-push", repo, pushable, detail))
    else:
        results.append(Result("git-push", repo, False, "not checked, since git-read failed"))
    if which("gh") is not None:
        code, out = runner(["gh", "api", f"repos/{repo}", "--jq", ".permissions.push"], root)
        if code != 0:
            results.append(Result("github-api", repo, False, github_reason(repo, out)))
        elif out.strip() != "true":
            results.append(Result("github-api", repo, False, f"this GitHub account has read but not push on {repo}"))
        else:
            results.append(Result("github-api", repo, True))
    return results


def version_tuple(text: str) -> tuple[int, ...] | None:
    found = re.search(r"(\d+(?:\.\d+)*)", text)
    return tuple(int(part) for part in found.group(1).split(".")) if found else None


def check_tool(name: str, minimum: str, root: Path, runner: Runner, which: Which) -> Result:
    if which(name) is None:
        return Result("tool", name, False, f"{name} is not on PATH; {SETUP}")
    code, out = runner([name, "--version"], root)
    have, want = version_tuple(out), version_tuple(minimum)
    if code != 0 or have is None or want is None:
        return Result("tool", name, False, f"`{name} --version` gave no version ({last(out)})")
    if have < want:
        return Result(
            "tool",
            name,
            False,
            f"{name} {'.'.join(map(str, have))} is older than {minimum}; update it in the environment's setup script",
        )
    return Result("tool", name, True, ".".join(map(str, have)))


def check_deps(root: Path, runner: Runner, which: Which) -> list[Result]:
    results: list[Result] = []
    if (root / "uv.lock").is_file():
        if which("uv") is None:
            results.append(Result("deps", "uv.lock", False, f"uv is not on PATH; {SETUP}"))
        else:
            code, out = runner(["uv", "sync", "--locked", "--check"], root)
            if code == 0:
                results.append(Result("deps", "uv.lock", True))
            elif "needs to be updated" in out:
                detail = (
                    "uv.lock is out of date with pyproject.toml; run uv lock, commit uv.lock, then uv sync --locked"
                )
                results.append(Result("deps", "uv.lock", False, detail))
            else:
                results.append(Result("deps", "uv.lock", False, "the venv is missing or stale; run uv sync --locked"))
    lock, modules = root / "bun.lock", root / "node_modules"
    if lock.is_file():
        fix = "run bun install --frozen-lockfile"
        if which("bun") is None:
            results.append(Result("deps", "bun.lock", False, f"bun is not on PATH; {SETUP}"))
        elif not modules.is_dir():
            results.append(Result("deps", "bun.lock", False, f"node_modules is missing; {fix}"))
        elif not any(modules.iterdir()):
            results.append(Result("deps", "bun.lock", False, f"node_modules is empty; {fix}"))
        elif modules.stat().st_mtime < lock.stat().st_mtime:
            results.append(Result("deps", "bun.lock", False, f"node_modules is older than bun.lock; {fix}"))
        else:
            results.append(Result("deps", "bun.lock", True))
    return results


def http_status(url: str, root: Path, runner: Runner) -> str:
    code, out = runner(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "15", url], root)
    return out.strip()[-3:] if code == 0 else "000"


def check_secret(
    spec: Mapping[str, Any], project: str | None, owner: str | None, root: Path, runner: Runner, which: Which
) -> Result:
    fallback = spec.get("fallback")
    if owner and isinstance(fallback, str) and not fallback.startswith(f"{owner}-"):
        name = str(spec.get("name") or fallback)
        detail = f"{fallback} is not a {owner}- secret; each project reads only its own secrets (directive 37)"
        return Result("secret", name, False, detail)
    found = find_secret(spec, project, root, runner, which)
    return Result(found.check, found.target, found.ok, found.detail, not spec.get("optional", False))


def find_secret(spec: Mapping[str, Any], project: str | None, root: Path, runner: Runner, which: Which) -> Result:
    name = str(spec.get("name") or spec.get("fallback") or spec.get("env") or "?")
    tried: list[str] = []
    probe = spec.get("probe")
    if isinstance(probe, str):
        status = http_status(probe, root, runner)
        if status.startswith("2"):
            return Result("secret", name, True, "the environment's network secret works")
        tried.append(f"{probe.split('/')[2]} answered {status}")
    env = spec.get("env")
    if isinstance(env, str):
        if os.environ.get(env):
            return Result("secret", name, True, f"present in ${env}")
        tried.append(f"${env} is unset")
    fallback = spec.get("fallback")
    if isinstance(fallback, str):
        place = project or "no [gcloud] project set"
        api = f"https://secretmanager.googleapis.com/v1/projects/{place}/secrets/{fallback}"
        if http_status(api, root, runner) == "200":
            return Result("secret", name, True, f"stored in Secret Manager as {fallback}")
        if which("gcloud") is not None:
            code, _ = runner(
                ["gcloud", "secrets", "describe", fallback, f"--project={place}", "--format=value(name)"], root
            )
            if code == 0:
                return Result("secret", name, True, f"stored in Secret Manager as {fallback} (gcloud)")
        tried.append(f"Secret Manager {fallback} in {place} unreachable (no network secret, no gcloud account)")
    if not tried:
        return Result("secret", name, False, "no probe, env or fallback configured; add one in preflight.toml")
    fixes: list[str] = []
    if isinstance(probe, str):
        fixes.append(f"add a network secret for {probe.split('/')[2]} in the environment's settings (David)")
    if isinstance(env, str):
        fixes.append(f"set ${env}")
    if isinstance(fallback, str):
        fixes.append(f"grant this environment Secret Accessor on {fallback}")
    return Result("secret", name, False, "; ".join(tried) + "; fix: " + ", or ".join(fixes))


def check_need(spec: Mapping[str, Any], root: Path, runner: Runner, which: Which) -> Result:
    device = str(spec.get("device", "?"))
    steps = str(spec.get("steps", "its steps"))
    probe = [str(part) for part in cast(list[Any], spec.get("probe", []))]
    if not probe:
        return Result("needs", device, False, f"no probe set for {device} in preflight.toml; add one", required=False)
    here = which(probe[0]) is not None and runner(probe, root)[0] == 0
    detail = "here" if here else f"{device} is not here; run {steps} through the Mac queue (directive 33)"
    return Result("needs", device, here, detail, required=False)


def substrate(system: str) -> Result:
    kind = "mac" if system == "darwin" else "cloud"
    detail = "shared devices (Pixel, signed-in Chrome, Mac apps) are not here" if kind == "cloud" else ""
    return Result("substrate", kind, True, detail)


def setup_state() -> Path:
    return Path(os.environ.get("PREFLIGHT_STATE", "/var/lib/preflight")) / "setup-failures"


def never_set_up(root: Path) -> Result:
    folder = root.resolve().parent
    detail = (
        "this cloud session's environment ran no setup script (a project thread starts in Anthropic's default "
        "environment, above the checkouts, so neither the setup script nor any repo's SessionStart hook runs), so git, "
        f"gh and the dev tools may be missing or old; run: cd {folder} && bash {folder}/template-py/devtools/preflight/setup.sh"
    )
    return Result("setup", "script", False, detail)


def setup_failures(path: Path, root: Path | None = None, cloud: bool = False) -> list[Result]:
    try:
        named = path.read_text(encoding="utf-8").split()
    except OSError:
        return [never_set_up(root)] if cloud and root is not None else []
    detail = (
        "its download failed its sha256 check in the setup script, so it was not installed; compare the pin in "
        "template-py's devtools/preflight/setup.sh with the release, fix the pin or the source, then rerun the setup script"
    )
    unpinned = (
        "the dev tools did not install from the pinned commit (template-py's devtools/preflight.toml [devtools] commit) "
        "with its uv.lock hashes; check that the commit is on origin and its uv.lock is current, then rerun the setup script"
    )
    return [Result("setup", tool, False, unpinned if tool == "devtools" else detail) for tool in dict.fromkeys(named)]


def devtools_pin(root: Path) -> str | None:
    for candidate in (
        root / CONFIG,
        root / "devtools" / CONFIG,
        root.resolve().parent / "template-py" / "devtools" / CONFIG,
    ):
        try:
            data = tomllib.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        commit = cast(dict[str, Any], data.get("devtools", {})).get("commit")
        if isinstance(commit, str):
            return commit
    return None


def devtools_drift(root: Path, failures: Path) -> list[Result]:
    pin = devtools_pin(root)
    record = failures.parent / "devtools-commit"
    if pin is None or not failures.exists() or "devtools" in failures.read_text(encoding="utf-8").split():
        return []
    try:
        installed = record.read_text(encoding="utf-8").strip()
    except OSError:
        installed = ""
    if installed == pin:
        return []
    have = f"are at {installed[:12]}" if installed else "were not installed by the setup script"
    detail = f"the dev tools {have}, but the pin is {pin[:12]}; rerun the setup script so they install from the pin"
    return [Result("setup", "devtools", False, detail)]


def owner_of(config: Mapping[str, Any], repos: list[str]) -> str | None:
    return repos[0].split("/")[-1] if repos else None


def load(root: Path) -> dict[str, Any]:
    path = root / CONFIG
    if not path.is_file():
        return {}
    return tomllib.loads(path.read_text())


def preflight(
    root: Path,
    config: Mapping[str, Any],
    runner: Runner = run,
    which: Which = shutil.which,
    system: str = sys.platform,
    failures: Path | None = None,
    cloud: bool | None = None,
) -> list[Result]:
    remote = os.environ.get("CLAUDE_CODE_REMOTE") == "true" if cloud is None else cloud
    state = failures or setup_state()
    results: list[Result] = [substrate(system), *setup_failures(state, root, remote), *devtools_drift(root, state)]
    repos: list[str] = []
    mine = origin(root, runner)
    if mine is None:
        detail = "this checkout has no GitHub origin; clone it from github.com, or git remote add origin <url>"
        results.append(Result("git-origin", str(root), False, detail))
    else:
        repos.append(mine)
        code, trunk = runner(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], root)
        detail = (
            trunk.strip()
            if code == 0
            else "origin/HEAD is unset, so the gate cannot name the trunk; "
            "run git fetch origin && git remote set-head origin --auto"
        )
        results.append(Result("git-trunk", mine, code == 0, detail))
        code, shallow = runner(["git", "rev-parse", "--is-shallow-repository"], root)
        deep = shallow.strip() != "true"
        detail = (
            "" if deep else "this clone is shallow, so gates that read history fail; run git fetch --unshallow origin"
        )
        results.append(Result("git-history", mine, deep, detail))
    repos += [str(r) for r in cast(list[Any], config.get("repos", [])) if str(r) not in repos]
    for repo in repos:
        results += check_repo(repo, root, runner, which)
    for name, minimum in cast(dict[str, Any], config.get("tools", {})).items():
        results.append(check_tool(name, str(minimum), root, runner, which))
    if config.get("deps", True):
        results += check_deps(root, runner, which)
    project = cast(dict[str, Any], config.get("gcloud", {})).get("project")
    owner = owner_of(config, [mine] if mine else [])
    for spec in cast(list[Any], config.get("secret", [])):
        results.append(check_secret(cast(dict[str, Any], spec), project, owner, root, runner, which))
    for spec in cast(list[Any], config.get("needs", [])):
        results.append(check_need(cast(dict[str, Any], spec), root, runner, which))
    return results


GOOGLE = "googleapis.com"
NON_BLOCKING = {"deps", "substrate", "needs", "setup"}


def host_line(host: str, account: str) -> str:
    if host.endswith(GOOGLE):
        return f'    {host}: "GCP access token (with Service Account Key)" with the key of {account}'
    return f"    {host}: a network secret carrying that API's own key, in the header its docs name"


def project_block(root: Path, repo: str) -> tuple[str, str]:
    try:
        config = load(root)
    except tomllib.TOMLDecodeError as error:
        return root.name, f'Environment "{root.name}": preflight.toml is unreadable ({error}); fix it, then rerun'
    owner = repo.split("/")[-1]
    gcp = str(cast(dict[str, Any], config.get("gcloud", {})).get("project", "djdk-inc"))
    identity = cast(dict[str, Any], config.get("identity", {}))
    account = str(identity.get("account") or f"{owner}-agent@{gcp}.iam.gserviceaccount.com")
    if not re.match(rf"{re.escape(owner)}[-@]", account):
        return owner, f'Environment "{owner}": identity {account} is not a {owner} account; name one starting {owner}-'
    secrets = [cast(dict[str, Any], x) for x in cast(list[Any], config.get("secret", []))]
    listed = [str(r) for r in cast(list[Any], config.get("repos", []))] + ["djdk-inc/template-py"]
    repos = [repo] + [r for r in dict.fromkeys(listed) if r != repo]
    lines = [
        f'Environment "{owner}" (Claude Code sessions and scheduled runs for {repo})',
        f"  Repositories: {', '.join(repos)}",
        "  Setup script: the whole of template-py's devtools/preflight/setup.sh",
    ]
    hosts = sorted({str(x["probe"]).split("/")[2] for x in secrets if isinstance(x.get("probe"), str)})
    lines += (
        ["  Network secrets, one per host:", *(host_line(h, account) for h in hosts)]
        if hosts
        else ["  Network secrets: none"]
    )
    variables = sorted({str(x["env"]) for x in secrets if isinstance(x.get("env"), str)})
    if variables:
        lines.append(f"  Environment variables to set: {', '.join(variables)}")
    stored = [str(x["fallback"]) for x in secrets if isinstance(x.get("fallback"), str)]
    own = [name for name in stored if name.startswith(f"{owner}-")]
    if own:
        lines.append(f"  GCP ({gcp}): service account {account}, Secret Accessor on {', '.join(own)} only")
    for name in sorted(set(stored) - set(own)):
        lines.append(f"  Refused: {name} is not a {owner}- secret; this project gets no grant on it (directive 37)")
    return owner, "\n".join(lines)


def spec(parent: Path) -> str:
    blocks: list[str] = []
    fleet: set[str] = {"djdk-inc/template-py"}
    for root in sorted(p for p in parent.iterdir() if (p / ".git").exists()):
        repo = origin(root, run)
        if repo is None:
            continue
        fleet.add(repo)
        blocks.append(project_block(root, repo)[1])
    blocks.append(
        "\n".join(
            [
                'Environment "Fleet" (cross-repo scheduled runs: rollouts, health checks)',
                f"  Repositories: {', '.join(sorted(fleet))}",
                "  Setup script: the whole of template-py's devtools/preflight/setup.sh",
                "  Network secrets: none",
            ]
        )
    )
    blocks.append(
        "Every environment: no GitHub token in a network secret (directive 36); repos come from the Repositories list."
    )
    return "\n\n".join(blocks)


def git_dir(path: Path) -> Path | None:
    start = path if path.is_dir() else path.parent
    while not start.exists() and start != start.parent:
        start = start.parent
    code, found = run(["git", "rev-parse", "--path-format=absolute", "--git-dir"], start)
    return Path(found) if code == 0 else None


def state_path(root: Path) -> Path | None:
    found = git_dir(root)
    return found / "preflight" / "state.json" if found else None


def record(root: Path, passed: bool, red: list[str], blocking: list[str] | None = None) -> None:
    path = state_path(root)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    held = red if blocking is None else blocking
    state = {"pass": passed, "red": red, "blocking": held, "at": stamp, "root": str(root)}
    path.write_text(json.dumps(state))
    (path.parent / "guard.py").write_text(Path(__file__).read_text())


EDITS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
SAFE = {
    "preflight",
    "ls",
    "cat",
    "head",
    "tail",
    "grep",
    "rg",
    "find",
    "wc",
    "stat",
    "file",
    "echo",
    "printf",
    "pwd",
    "which",
    "true",
    "sleep",
    "diff",
    "jq",
    "tree",
    "du",
    "df",
    "cd",
    "date",
    "uname",
    "id",
    "whoami",
    "test",
    "[",
}
SAFE_GIT = {
    "fetch",
    "status",
    "log",
    "diff",
    "show",
    "remote",
    "rev-parse",
    "ls-remote",
    "ls-files",
    "describe",
    "symbolic-ref",
    "blame",
    "shortlog",
    "rev-list",
    "cat-file",
    "merge-base",
    "help",
    "version",
}
SAFE_UV = {"sync", "lock", "tree", "version", "help"}
OPERATORS = {";", "&&", "||", "|", "&", "|&", "(", ")"}


def segments(command: str) -> list[list[str]] | None:
    quiet = re.sub(r"(?:&|\d)?>>?\s*/dev/null|\d*>&\d", " ", command)
    lexer = shlex.shlex(quiet.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    parts: list[list[str]] = [[]]
    for token in tokens:
        if token in OPERATORS:
            parts.append([])
        else:
            parts[-1].append(token)
    return [p for p in parts if p]


def safe_segment(words: list[str]) -> bool:
    rest = [w for w in words if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w) is None]
    if any(re.fullmatch(r"[<>&|]*>[<>&|]*", w) for w in rest):
        return False
    if not rest:
        return True
    name, args = Path(rest[0]).name, rest[1:]
    if name == "git":
        sub = next((a for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] != "-C")), "")
        return sub in SAFE_GIT
    if name == "uv":
        return bool(args) and (args[0] in SAFE_UV or args[:2] == ["run", "preflight"])
    if name == "bun":
        return args[:1] == ["install"]
    return name in SAFE


def targets(event: Mapping[str, Any], cwd: Path) -> list[Path]:
    data = cast(dict[str, Any], event.get("tool_input") or {})
    found = [cwd]
    if str(event.get("tool_name", "")) in EDITS:
        raw = Path(str(data.get("file_path") or data.get("notebook_path") or "."))
        found = [raw if raw.is_absolute() else cwd / raw]
    for part in segments(str(data.get("command", ""))) or []:
        for word in part:
            candidate = Path(word).expanduser()
            candidate = candidate if candidate.is_absolute() else cwd / candidate
            if word not in {".", ".."} and "/" in word and candidate.exists():
                found.append(candidate)
    return found


def red_lines(path: Path) -> list[str] | None:
    state = state_path(path)
    if state is None or not state.is_file():
        return None
    try:
        data = cast(dict[str, Any], json.loads(state.read_text()))
    except (OSError, ValueError):
        return [f"preflight FAIL state {state}: the state is unreadable; rerun preflight"]
    if data.get("pass", True):
        return None
    held = cast(list[str], data.get("blocking", data.get("red", [])))
    return held or None


def guard(event: Mapping[str, Any]) -> str | None:
    tool = str(event.get("tool_name", ""))
    if tool not in EDITS and tool != "Bash":
        return None
    cwd = Path(str(event.get("cwd") or Path.cwd()))
    data = cast(dict[str, Any], event.get("tool_input") or {})
    if tool == "Bash":
        parts = segments(str(data.get("command", "")))
        if parts is not None and all(safe_segment(p) for p in parts):
            return None
    for path in targets(event, cwd):
        red = red_lines(path)
        if red is not None:
            root = (git_dir(path) or path).parent.name
            body = "\n".join(red)
            return (
                f"preflight is red for {root} ({DIRECTIVE}), so repo writes wait until it is fixed:\n{body}\n"
                "Fix what you can (read-only commands, git fetch, uv sync, bun install and preflight stay allowed), "
                "then rerun preflight; report what you cannot fix."
            )
    return None


def verdict(results: list[Result]) -> str:
    red = [r for r in results if r.blocks]
    if red:
        return f"preflight: FAIL, {len(red)} of {len(results)} checks red; report the lines above, do not start repo work ({DIRECTIVE})"
    return f"preflight: PASS, {len(results)} checks green"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="preflight", description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--root", type=Path, default=None, help="the repo to check (default: the git root here)")
    parser.add_argument("--json", action="store_true", help="print one JSON record per check instead of lines")
    parser.add_argument(
        "--hook", action="store_true", help="SessionStart: always exit 0 so the session starts and reads the lines"
    )
    parser.add_argument(
        "--guard", action="store_true", help="PreToolUse: read the hook event on stdin, deny repo writes while red"
    )
    parser.add_argument("--spec", type=Path, default=None, help="print the environment settings for these checkouts")
    args = parser.parse_args(argv)
    if args.spec is not None:
        print(spec(cast(Path, args.spec)))
        return 0
    if args.guard:
        reason = guard(cast(dict[str, Any], json.loads(sys.stdin.read() or "{}")))
        if reason is not None:
            decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
            print(json.dumps({"hookSpecificOutput": decision}))
        return 0
    root = cast(Path | None, args.root)
    if root is None:
        code, top = run(["git", "rev-parse", "--show-toplevel"], Path.cwd())
        root = Path(top) if code == 0 else Path.cwd()
    results = preflight(root.resolve(), load(root))
    red = [r for r in results if r.blocks]
    blocking = [r.line() for r in red if r.check not in NON_BLOCKING]
    record(root.resolve(), not red, [r.line() for r in red], blocking)
    for result in results:
        print(json.dumps(result.__dict__) if args.json else result.line())
    line = verdict(results)
    print(json.dumps({"verdict": line, "pass": not any(r.blocks for r in results)}) if args.json else line)
    return 0 if args.hook or not any(r.blocks for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
