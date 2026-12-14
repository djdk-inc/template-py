"""mirror pins: nothing installs outside a lock, and everything else is pinned (PRODUCT.md FR-8, FR-9).

    mirror pins [ROOT]

Scans every tracked file (every file when ROOT is not a git checkout) line by line and names each hit by file and
line. A line continued with a backslash, or a bracket left open across lines, is also read joined, and a hit only the
joined text shows is named at its first line. Markdown is scanned in its fenced code blocks only (``` or ~~~), since
prose names the banned forms to forbid them. Lock files are skipped: `mirror check` reads those.

Unlocked installs (FR-8): a download run unchecked (piped into a shell or an interpreter reading stdin, through
`tee` or `|&` or not; `bash <(curl ...)`; `bash < <(curl ...)`; `sh -c "$(curl ...)"` or a backtick form); a
`pip install` (pip, pip3, pip3.12, `python -m pip`, `pip.main([...])`) without `--require-hashes` as a whole flag of
that same command; `uv run --with` or `--with-requirements`; `uvx`, `uv tool install`, `uv tool run`, `bunx`, `bun x`,
`npx`, `npm exec`, a global `npm install`, `bun add` or `pnpm add` (`-g`, `--global`, `--location=global`),
`yarn global add`, `npm create`, `npm init <x>`, `yarn create`, `pnpm create`, `bun create`, `pnpm dlx`, `yarn dlx` or
`pipx` of a package, or a `--with` extra, without an exact version (`name==x.y.z` or `name@x.y.z`; a range is not
exact), or of a git source without a tag or commit. Global flags before the subcommand (`uv --quiet run`,
`npm --prefix . exec`) are read as if they came after it. A tracked `.py` with inline script metadata
(`# /// script`) whose `dependencies` name one without `==x.y.z`. In `.claude/settings.json`, an allow rule for any of
these, or one whose wildcard covers a runner (`Bash(uv *)`, `Bash(uv tool:*)`, `Bash(python -m *)`, `Bash(*)`): the
rule is matched as Claude Code matches it, `*` for any text and a trailing `:*` for any continuation, against a fixed
list of unpinned runner commands. An MCP server in `.mcp.json` started by a runner without an exact version.

Pins (FR-9): a container image without a `@sha256:` digest of 64 hex digits (`FROM`, including through a build arg's
default, `COPY --from=`, `RUN --mount=...,from=`, `image:` including a `${VAR:-default}` default, a workflow
`container:` or service, `docker run`, `docker://`, each step `name` of a Cloud Build `cloudbuild*.json|yaml`), a
Dockerfile `ADD` of an http(s) URL without `--checksum=sha256:`, `:latest` anywhere in an image reference, and a
GitHub Action used by anything but a full commit SHA other than all zeros. Workflows and Cloud Build files are also
read as YAML, so flow style (`steps: [{uses: ...}]`) is checked. A Dockerfile written by a shell heredoc
(`cat > Dockerfile <<EOF`, `docker build - <<EOF`) in a `.sh` file is read as a Dockerfile; one built inside Python
code is not.

A repo skips a tracked file with a reason in `pyproject.toml` `[tool.pins.skip]` or `package.json`
`"pins": {"skip": {...}}`: `"tests/fixtures/cases.toml" = "the scanner's own fixtures"`. An entry that is a glob, names
no tracked file or gives no reason is itself a hit.

Dependabot (security-infrastructure FR16): see `mirror.dependabot`.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from mirror import dependabot

LOCKS = {"uv.lock", "bun.lock", "bun.lockb", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock"}
SKIPPED_DIRS = {".git", "node_modules", ".venv", "work", "__pycache__"}
SHA = re.compile(r"^[0-9a-f]{40}$")
ZERO_SHA = "0" * 40
TAG = re.compile(r"^v?\d+(\.\d+)+([.-][\w.]+)?$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}(?![0-9a-zA-Z])")
PY_EXACT = re.compile(r"^[A-Za-z0-9][\w.-]*(\[[\w,.-]+\])?==v?\d+(\.\d+)*([-.+]?[A-Za-z0-9]+)*$")
AT_EXACT = re.compile(r"^(@[\w.-]+/)?[A-Za-z0-9][\w.-]*@v?\d+\.\d+\.\d+([-+][\w.-]+)?$")
SPEC = re.compile(r"^(git\+\S+|https?://\S+|\*|[@A-Za-z0-9][\w.@/+=:<>!~^*,\[\]-]*)$")
CONSTANT = re.compile(r"^[A-Z_][A-Z0-9_]*$")
GIT_SOURCE = re.compile(r"git\+(?:https?|ssh)://[^\s'\"`)]+")
SHELLS = r"(?:ba|z|da|k)?sh"
INTERPRETERS = r"python[\d.]*|node|perl|ruby"
PREFIX = r"(?:(?:\S*/)?(?:sudo(?:\s+-\S+)*|env(?:\s+-\S+)*(?:\s+\w+=\S*)*)\s+)*"
DOWNLOAD = r"\b(?:curl|wget)\b"
PIPED = re.compile(
    rf"{DOWNLOAD}[^\n]*?\|&?\s*{PREFIX}(?:/\S*/)?(?:(?P<shell>{SHELLS})|(?P<interpreter>{INTERPRETERS}))\b"
    r"(?P<rest>\s*[^\s|;&]*)"
)
SUBSTITUTED = re.compile(
    rf"(?:\b(?:{SHELLS}|source|{INTERPRETERS})|(?:^|\s)\.)\s+(?:-\S+\s+)*(?:<\s*)?<\(\s*{PREFIX}{DOWNLOAD}"
    rf"|(?:\b{SHELLS}\s+-c|\bpython[\d.]*\s+-c|\b(?:node|perl|ruby)\s+-e|\beval)\s+[\"']?(?:\$\(|`)\s*{PREFIX}{DOWNLOAD}"
)
PIP = re.compile(r"\bpip(?:\d+(?:\.\d+)*)?\s+install\b")
PIP_MAIN = re.compile(r"\bpip(?:\.\w+)*\.main\s*\(")
REQUIRE_HASHES = re.compile(r"(?<![\w-])--require-hashes(?![\w-])")
SEGMENT = re.compile(r"&&|\|\||[;|&]")
COMMENT = re.compile(r"(?:^|\s)(?:#|//).*$")
RUNNERS = re.compile(
    r"\b(uvx|bunx|pnpx|npx|bun\s+x|npm\s+(?:exec|install|i|add)|pnpm\s+dlx|yarn\s+dlx|pipx\s+(?:install|run)"
    r"|uv\s+tool\s+(?:install|run)|uv\s+run|bun\s+(?:add|install|a|i)|pnpm\s+(?:add|install|i)|yarn\s+global\s+add"
    r"|npm\s+(?:create|init)|(?:yarn|pnpm|bun)\s+create)\b((?:\s+[^\s;|&]+)*)"
)
FROM = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", re.IGNORECASE)
ARG = re.compile(r"^\s*ARG\s+(\w+)(?:=(\S*))?", re.IGNORECASE)
ADD = re.compile(r"^\s*ADD\s+(.*)$", re.IGNORECASE)
MOUNT_FROM = re.compile(r"--mount=\S*?(?<![\w-])from=([^,\s]+)")
RUN = re.compile(r"^\s*RUN\b", re.IGNORECASE)
CHECKSUM = re.compile(r"^--checksum=sha256:[0-9a-f]{64}$")
COPY_FROM = re.compile(r"^\s*COPY\b.*?\s--from=(\S+)", re.IGNORECASE)
BUILD_ARG = re.compile(r"\$\{(\w+)(?::?-([^}]*))?\}|\$(\w+)")
DOCKERFILE = re.compile(r"(^|/)((docker|container)file[^/]*|[^/]+\.(docker|container)file)$", re.IGNORECASE)
IMAGE_KEY = re.compile(r"^\s*-?\s*image:\s*['\"]?([^\s'\"#]+)")
CONTAINER_KEY = re.compile(r"^\s*container:\s*['\"]?([^\s'\"#{]+)")
DOCKER_RUN = re.compile(r"\b(?:docker|podman)\s+(?:run|pull|create)\b((?:\s+[^\s;|&]+)*)")
DOCKER_VALUE_FLAGS = {
    "-e",
    "--env",
    "-v",
    "--volume",
    "--name",
    "-p",
    "--publish",
    "--network",
    "--entrypoint",
    "-w",
    "--workdir",
    "--platform",
    "-u",
    "--user",
    "--mount",
    "--env-file",
    "-l",
    "--label",
    "--cpus",
    "-m",
    "--memory",
    "--add-host",
    "--tmpfs",
    "--device",
    "-h",
    "--hostname",
}
USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?([^\s'\"#]+)")
LATEST = re.compile(r"(?<![\w./-])([a-z0-9][a-z0-9./_-]*):latest\b")
OWN_IMAGES = "djdk-inc"
BASE_IMAGES = {"python", "node", "ubuntu", "debian", "alpine", "busybox", "golang", "rust", "oven/bun"}
UV_VALUES = {
    "--python",
    "-p",
    "--index",
    "--index-url",
    "-i",
    "--extra-index-url",
    "--default-index",
    "--find-links",
    "-f",
    "--python-preference",
    "--constraints",
    "-c",
    "--overrides",
    "--build-constraints",
    "-b",
    "--env-file",
    "--with-editable",
    "--refresh-package",
    "--reinstall-package",
    "--upgrade-package",
    "-P",
    "--index-strategy",
    "--keyring-provider",
    "--resolution",
    "--prerelease",
    "--exclude-newer",
    "--link-mode",
    "--config-file",
    "--directory",
    "--project",
    "--cache-dir",
    "--color",
    "--config-setting",
    "-C",
}
NPM_VALUES = {
    "--registry",
    "-c",
    "--call",
    "--cache",
    "--userconfig",
    "--prefix",
    "--workspace",
    "-w",
    "--loglevel",
    "--location",
}
PIPX_VALUES = {"--python", "--pip-args", "--index-url", "-i", "--suffix"}
GLOBAL_TOOLS = re.compile(r"(?<![\w.-])(?:\S*/)?(uv|npm|pnpm|yarn|bun|pipx|pip[\d.]*)(?=\s+-)")
GLOBAL_VALUES = {
    "uv": {"--directory", "--project", "--cache-dir", "--config-file", "--color", "--python", "-p"},
    "npm": {"--prefix", "--registry", "--cache", "--userconfig", "--loglevel", "-w", "--workspace", "--location"},
    "pnpm": {"--dir", "-C", "--filter", "-F"},
    "yarn": {"--cwd"},
    "bun": {"--cwd", "--config", "-c"},
    "pip": {"--log", "--proxy", "--cache-dir", "--python", "--retries", "--timeout", "--exists-action", "--cert"},
    "pipx": set[str](),
}
RUNNER_SAMPLES = (
    "uv run --with requests x.py",
    "uv --quiet run --with requests x.py",
    "uv tool install ruff",
    "uv tool run ruff",
    "uv pip install requests",
    "uvx ruff",
    "bun x cowsay",
    "bunx cowsay",
    "bun add -g cowsay",
    "bun create vite",
    "npm exec cowsay",
    "npm --prefix . exec cowsay",
    "npm install -g cowsay",
    "npm create vite",
    "npm init vite",
    "npx cowsay",
    "pnpm dlx cowsay",
    "pnpm create vite",
    "pnpm add -g cowsay",
    "yarn dlx cowsay",
    "yarn create vite",
    "pip install requests",
    "pip3 install requests",
    "pip --quiet install requests",
    "python -m pip install requests",
    "python3 -m pip install requests",
    "pipx run cowsay",
    "pipx install cowsay",
    ".venv/bin/pip install requests",
    ".venv/bin/python -m pip install requests",
)
CLOUDBUILD = re.compile(r"(^|/)cloudbuild[^/]*\.(json|ya?ml)$")
WORKFLOW = re.compile(r"(^|/)\.github/workflows/[^/]+\.ya?ml$|(^|/)action\.ya?ml$")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
DOCKER_HEREDOC = re.compile(r"(?i)dockerfile|containerfile|\b(?:docker|podman)\s+(?:buildx\s+)?build\b.*\s-(?:\s|$)")
SPAN = 20


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    why: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.why}"


@dataclass(frozen=True)
class Runner:
    tool: str
    packages: list[str]
    extras: list[str]
    requirements: bool


def pinned_git(source: str) -> bool:
    source = source.split("#", 1)[0]
    ref = source.rpartition("@")[2] if "@" in source.split("://", 1)[1] else ""
    return bool(SHA.match(ref) or TAG.match(ref))


def family(tool: str) -> str:
    if tool.startswith(("uvx", "uv ")):
        return "uv"
    if tool.startswith("pipx"):
        return "pipx"
    return "npm"


def parse_runner(tool: str, words: list[str]) -> Runner | None:
    kind = family(tool)
    named = {"uv": {"--from"}, "pipx": {"--spec"}, "npm": {"-p", "--package"}}[kind]
    values = {"uv": UV_VALUES, "pipx": PIPX_VALUES, "npm": NPM_VALUES}[kind]
    head = tool.split()
    global_install = head[0] in {"npm", "bun", "pnpm"} and head[1] in {"install", "i", "add", "a"}
    installs = global_install or tool in {"uv tool install", "pipx install", "yarn global add"}
    flagged: list[str] = []
    extras: list[str] = []
    positionals: list[str] = []
    requirements = False
    pending: str | None = None
    rest = False
    for word in words:
        if word.startswith("#"):
            break
        if pending is not None:
            if pending in named:
                flagged.append(word)
            elif pending in {"--with", "-w"} and kind == "uv":
                extras += [w for w in word.strip("'\"").split(",") if w]
            pending = None
        elif rest or not word.startswith("-") or word == "-":
            positionals.append(word)
            if not installs:
                break
        elif word == "--":
            rest = True
        elif "=" in word and word.startswith("--"):
            flag, value = word.split("=", 1)
            if flag in named:
                flagged.append(value)
            elif flag == "--with" and kind == "uv":
                extras += [w for w in value.strip("'\"").split(",") if w]
            elif flag == "--with-requirements":
                requirements = True
        elif word == "--with-requirements":
            requirements = True
            pending = word
        elif word in named or word in values or (kind == "uv" and word in {"--with", "-w"}):
            pending = word
    if global_install:
        if not global_flag(words):
            return None
        return Runner(tool, [w for w in positionals if w != "global"], [], False)
    if tool == "yarn global add":
        return Runner(tool, positionals, [], False)
    if tool == "uv run":
        return Runner(tool, [], extras, requirements)
    return Runner(tool, flagged or (positionals if tool == "pipx install" else positionals[:1]), extras, requirements)


def global_flag(words: list[str]) -> bool:
    pairs = zip(words, [*words[1:], ""], strict=False)
    return any(w in {"-g", "--global", "--location=global"} or (w, n) == ("--location", "global") for w, n in pairs)


def hoisted(line: str) -> str:
    out = line
    for match in reversed(list(GLOBAL_TOOLS.finditer(line))):
        tool = match.group(1)
        kind = "pip" if tool.startswith("pip") and tool != "pipx" else tool
        rest = out[match.end() :]
        tokens = list(re.finditer(r"\S+", rest))
        flags: list[str] = []
        index = 0
        while index < len(tokens) and tokens[index].group().startswith("-") and tokens[index].group() != "--":
            word = tokens[index].group()
            flags.append(word)
            if "=" not in word and word in GLOBAL_VALUES.get(kind, set()) and index + 1 < len(tokens):
                index += 1
                flags.append(tokens[index].group())
            index += 1
        if not flags or index >= len(tokens) or not re.fullmatch(r"[a-z][\w-]*", tokens[index].group()):
            continue
        sub = tokens[index]
        out = out[: match.end()] + " " + sub.group() + " " + " ".join(flags) + rest[sub.end() :]
    return out


def clean_target(word: str) -> str:
    return word.strip("'\"`,)")


def unpinned(target: str) -> bool:
    return not (PY_EXACT.match(target) or AT_EXACT.match(target))


def runner_hits(line: str) -> Iterator[str]:
    for match in RUNNERS.finditer(line):
        tool = re.sub(r"\s+", " ", match.group(1))
        runner = parse_runner(tool, match.group(2).split())
        if runner is None:
            continue
        if runner.requirements:
            yield f"{tool} --with-requirements installs outside the lock; add them to the project's dependencies"
        for target in (clean_target(w) for w in runner.packages):
            if not target or not SPEC.match(target) or CONSTANT.match(target):
                continue
            if "git+" in target:
                if not pinned_git(target):
                    yield f"{tool} installs {target} from a moving git ref; pin a tag or commit"
            elif target.startswith((".", "/")):
                continue
            elif unpinned(target):
                yield f"{tool} {target} runs whatever version is newest; pin it (name==x.y.z or name@x.y.z) or lock it"
        for extra in (clean_target(w) for w in runner.extras):
            if not extra or not SPEC.match(extra) or CONSTANT.match(extra) or extra.startswith((".", "/")):
                continue
            if "git+" in extra and not pinned_git(extra):
                yield f"{tool} --with {extra} installs from a moving git ref; pin a tag or commit"
            elif "git+" not in extra and unpinned(extra):
                yield f"{tool} --with {extra} installs whatever version is newest; pin it (name==x.y.z)"


def download_hits(line: str) -> Iterator[str]:
    for match in PIPED.finditer(line):
        if match.group("shell"):
            yield "pipes a download into a shell; download, check its sha256, then run it"
            return
        token = match.group("rest").strip().strip("'\"`)")
        if token in {"", "-", "*"}:
            yield f"pipes a download into {match.group('interpreter')}; download, check its sha256, then run it"
            return
    if SUBSTITUTED.search(line):
        yield "runs a download unchecked; download, check its sha256, then run it"


def docker_image(words: list[str]) -> str:
    skip = False
    for word in words:
        if skip:
            skip = False
        elif word in DOCKER_VALUE_FLAGS:
            skip = True
        elif not word.startswith("-"):
            return word.strip("'\"`,)")
    return ""


def image_ref_hit(image: str, stages: set[str]) -> str | None:
    if image.lower() == "scratch" or image.lower() in stages or image.startswith(("$", "{")):
        return None
    if DIGEST.search(image):
        return None
    if "@sha256:" in image:
        return f"image {image} has no full digest (@sha256: and 64 hex digits)"
    return f"image {image} is not pinned by digest (@sha256:...)"


def yaml_image_hit(image: str, stages: set[str]) -> str | None:
    value, missing = resolved(image, {})
    if missing is not None:
        return None if image.startswith("$") else image_ref_hit(image, stages)
    return image_ref_hit(value, stages)


def resolved(image: str, args: Mapping[str, str | None]) -> tuple[str, str | None]:
    missing: list[str] = []

    def value(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(3)
        default = args.get(name)
        if default is None:
            default = match.group(2)
        if default is None:
            missing.append(name)
            return match.group(0)
        return default

    out = BUILD_ARG.sub(value, image)
    return out, (missing[0] if missing else None)


def dockerfile_hits(line: str, stages: set[str], args: dict[str, str | None]) -> Iterator[str]:
    if arg := ARG.match(line):
        args[arg.group(1)] = arg.group(2).strip("'\"") if arg.group(2) is not None else None
        return
    if match := FROM.match(line):
        image, missing = resolved(match.group(1), args)
        if match.group(2):
            stages.add(match.group(2).lower())
        if missing is not None:
            yield f"image {match.group(1)} comes from build arg {missing}, which has no default; pin a default by digest"
        elif why := image_ref_hit(image, stages):
            yield why
        return
    if added := ADD.match(line):
        words = [w.strip("'\",[]") for w in added.group(1).split()]
        checked = any(CHECKSUM.match(w) for w in words)
        sources = [w for w in words if w and not w.startswith("--")][:-1]
        for source in sources:
            if re.match(r"^https?://", source) and not checked:
                yield f"ADD {source} has no --checksum=sha256:; pin the download's sha256"
        return
    if RUN.match(line):
        for source in MOUNT_FROM.findall(line):
            source = source.strip("'\"")
            if source.isdigit() or source.lower() in stages:
                continue
            image, missing = resolved(source, args)
            if missing is not None:
                yield f"RUN --mount from={source} comes from build arg {missing}, which has no default; pin it"
            elif why := image_ref_hit(image, stages):
                yield why
        return
    if copied := COPY_FROM.match(line):
        source = copied.group(1).strip("'\"")
        if source.isdigit() or source.lower() in stages:
            return
        image, missing = resolved(source, args)
        if missing is not None:
            yield f"COPY --from={source} comes from build arg {missing}, which has no default; pin a default by digest"
        elif why := image_ref_hit(image, stages):
            yield why


def uses_hit(ref: str) -> str | None:
    if ref.startswith("./"):
        return None
    if ref.startswith("docker://"):
        return None if DIGEST.search(ref) else f"action {ref} is not pinned by digest"
    version = ref.rpartition("@")[2] if "@" in ref else ""
    if version == ZERO_SHA:
        return f"action {ref} names the all-zero SHA, which is no commit; pin a real commit SHA"
    return None if SHA.match(version) else f"action {ref} is not pinned to a full commit SHA"


def pip_installs(segment: str) -> bool:
    if PIP.search(segment):
        return True
    called = PIP_MAIN.search(segment)
    return called is not None and re.search(r"[\"'\s(\[]install\b", segment[called.end() :]) is not None


def pip_hits(line: str) -> Iterator[str]:
    code = COMMENT.sub("", line)
    for segment in SEGMENT.split(code):
        if not pip_installs(segment) or REQUIRE_HASHES.search(segment):
            continue
        if re.search(r"(?:^|[\s\"'])(?:-r|--requirement)(?:[\s=\"']|$)", segment):
            yield "pip install -r without --require-hashes; hash the requirements"
        else:
            yield "pip install without --require-hashes; lock it"
        return


def line_hits(path: str, text: str, stages: set[str]) -> Iterator[str]:
    flat = re.sub(r"[\"']\s*,\s*[\"']", " ", text)
    for line in dict.fromkeys([text, flat, hoisted(text), hoisted(flat)]):
        yield from download_hits(line)
        yield from pip_hits(line)
        yield from runner_hits(line)
        for source in GIT_SOURCE.findall(line):
            if not pinned_git(source) and not RUNNERS.search(line):
                yield f"{source} installs from a moving git ref; pin a tag or commit"
        if re.search(r"\.(ya?ml)$", path):
            used = USES.match(line)
            if used and (why := uses_hit(used.group(1))):
                yield why
            image = IMAGE_KEY.match(line) or CONTAINER_KEY.match(line)
            if image and (why := yaml_image_hit(image.group(1), stages)):
                yield why
        docker = DOCKER_RUN.search(line)
        if docker and (image := docker_image(docker.group(1).split())) and (why := image_ref_hit(image, stages)):
            yield why
        for latest in LATEST.findall(line):
            own = OWN_IMAGES in latest
            if not DIGEST.search(line) and not own and ("/" in latest or latest in BASE_IMAGES):
                yield f"image {latest}:latest floats on :latest"


def rule_command(rule: str) -> str | None:
    if rule.strip() in {"Bash", "Bash()"}:
        return "*"
    match = re.match(r"^Bash\((.*)\)$", rule.strip(), re.DOTALL)
    if match is None:
        return None
    command = match.group(1)
    return command[:-2] + " *" if command.endswith(":*") else command


def rule_pattern(command: str) -> re.Pattern[str]:
    return re.compile(
        "".join(".*" if part == "*" else re.escape(part) for part in re.split(r"(\*)", command)), re.DOTALL
    )


def covered_runner(command: str) -> str | None:
    pattern = rule_pattern(command.strip())
    return next((sample for sample in RUNNER_SAMPLES if pattern.fullmatch(sample)), None)


def settings_hits(path: str, text: str) -> list[Hit]:
    try:
        data = cast(dict[str, Any], json.loads(text))
    except json.JSONDecodeError:
        return []
    lines = text.splitlines()

    def at(needle: str) -> int:
        return next((n for n, line in enumerate(lines, 1) if needle in line), 1)

    hits: list[Hit] = []
    for rule in cast(list[str], cast(dict[str, Any], data.get("permissions", {})).get("allow", [])):
        command = rule_command(rule)
        if command is None:
            continue
        found = list(dict.fromkeys(line_hits(path, command, set())))
        line = at(json.dumps(rule)[1:-1])
        if any("download" in why for why in found):
            hits.append(Hit(path, line, f"allow rule {rule} lets a download run unchecked"))
        elif found:
            hits.append(Hit(path, line, f"allow rule {rule} lets any package install or run unpinned"))
        elif sample := covered_runner(command):
            hits.append(Hit(path, line, f"allow rule {rule} also allows `{sample}`, an unpinned install; narrow it"))
    for command in commands_in(data):
        for why in dict.fromkeys(line_hits(path, command, set())):
            hits.append(Hit(path, at(json.dumps(command)[1:-1][:60]), why))
    return hits


def mcp_hits(path: str, text: str) -> list[Hit]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    lines = text.splitlines()
    hits: list[Hit] = []
    for group in ("mcpServers", "servers"):
        servers = cast(dict[str, Any], data).get(group)
        if not isinstance(servers, dict):
            continue
        for name, server in cast(dict[str, object], servers).items():
            if not isinstance(server, dict):
                continue
            spec = cast(dict[str, object], server)
            command = spec.get("command")
            args = spec.get("args", [])
            if not isinstance(command, str) or not isinstance(args, list):
                continue
            joined = " ".join([command, *(str(a) for a in cast(list[object], args))])
            line = next((n for n, text_line in enumerate(lines, 1) if json.dumps(name) in text_line), 1)
            for why in dict.fromkeys(line_hits(path, joined, set())):
                hits.append(Hit(path, line, f"MCP server {name}: {why}"))
    return hits


def commands_in(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for name, value in cast(dict[str, object], node).items():
            if name == "command" and isinstance(value, str):
                yield value
            elif name != "permissions":
                yield from commands_in(value)
    elif isinstance(node, list):
        for item in cast(list[object], node):
            yield from commands_in(item)


def is_mcp(path: str) -> bool:
    parts = Path(path).parts
    return parts[-1] == ".mcp.json" or (parts[-1] == "mcp.json" and ".claude" in parts)


def opened(line: str) -> int:
    return line.count("[") + line.count("(") - line.count("]") - line.count(")")


def spans(numbered: list[tuple[int, str]]) -> Iterator[tuple[int, int, str]]:
    index = 0
    while index < len(numbered):
        text = numbered[index][1].rstrip()
        depth = max(0, opened(text))
        end = index
        while end + 1 < len(numbered) and end - index < SPAN and (text.endswith("\\") or depth > 0):
            end += 1
            following = numbered[end][1].strip()
            text = (text[:-1].rstrip() if text.endswith("\\") else text) + " " + following
            depth = max(0, depth + opened(following))
        if end > index:
            yield index, end, text
            index = end + 1
        else:
            index += 1


def scanned_lines(path: str, text: str) -> list[tuple[int, str]]:
    if not path.endswith(".md"):
        return list(enumerate(text.splitlines(), 1))
    kept: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        marker = stripped[:3]
        if marker in {"```", "~~~"} and (fence is None or marker == fence):
            fence = None if fence else marker
            continue
        if fence:
            kept.append((number, line))
    return kept


def nth_line(lines: list[str], value: str, nth: int) -> int:
    found = [n for n, line in enumerate(lines, 1) if value in line]
    return found[min(nth, len(found) - 1)] if found else 1


def placed(text: str, pairs: list[tuple[str, str]], already: list[str]) -> list[tuple[int, str]]:
    lines = text.splitlines()
    left = Counter(already)
    used: Counter[str] = Counter()
    out: list[tuple[int, str]] = []
    for value, why in pairs:
        if left[why] > 0:
            left[why] -= 1
            continue
        out.append((nth_line(lines, value, used[value]), why))
        used[value] += 1
    return out


def loaded(path: str, text: str) -> object:
    try:
        return json.loads(text) if path.endswith(".json") else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError):
        return None


def cloudbuild_pairs(path: str, text: str) -> list[tuple[str, str]]:
    data = loaded(path, text)
    steps = cast(dict[str, Any], data).get("steps") if isinstance(data, dict) else None
    pairs: list[tuple[str, str]] = []
    for step in cast(list[object], steps) if isinstance(steps, list) else []:
        name = cast(dict[str, object], step).get("name") if isinstance(step, dict) else None
        if isinstance(name, str) and (why := yaml_image_hit(name, set())):
            pairs.append((name, why))
    return pairs


def workflow_pairs(node: object) -> Iterator[tuple[str, str]]:
    if isinstance(node, list):
        for item in cast(list[object], node):
            yield from workflow_pairs(item)
        return
    if not isinstance(node, dict):
        return
    for name, value in cast(dict[str, object], node).items():
        if name == "uses" and isinstance(value, str) and "${{" not in value:
            if why := uses_hit(value):
                yield value, why
        elif name in {"container", "services"}:
            for ref in workflow_images(name, value):
                if "${{" not in ref and (why := yaml_image_hit(ref, set())):
                    yield ref, why
        yield from workflow_pairs(value)


def workflow_images(name: str, value: object) -> list[str]:
    images: list[object] = [value]
    if name == "services":
        images = list(cast(dict[str, object], value).values()) if isinstance(value, dict) else []
    refs = [cast(dict[str, object], i).get("image") if isinstance(i, dict) else i for i in images]
    return [r for r in refs if isinstance(r, str)]


def inline_script_hits(text: str) -> Iterator[tuple[int, str]]:
    lines = text.splitlines()
    start = next((n for n, line in enumerate(lines) if line.rstrip() == "# /// script"), None)
    if start is None:
        return
    end = next((n for n in range(start + 1, len(lines)) if lines[n].rstrip() == "# ///"), None)
    if end is None:
        return
    body = "\n".join(line[2:] if line.startswith("# ") else line[1:] for line in lines[start + 1 : end])
    try:
        meta = tomllib.loads(body)
    except tomllib.TOMLDecodeError:
        return
    for dependency in cast(list[object], meta.get("dependencies", [])):
        if not isinstance(dependency, str):
            continue
        spec = re.sub(r"\s+", "", dependency.split(";", 1)[0])
        if "@" in spec and "git+" in spec:
            exact = pinned_git(spec[spec.index("git+") :])
        else:
            exact = "@" not in spec and bool(PY_EXACT.match(spec))
        if not exact:
            number = next((n + 1 for n in range(start, end) if dependency in lines[n]), start + 1)
            yield number, f"inline script dependency {spec} installs whatever version is newest; pin it (name==x.y.z)"


def heredoc_dockerfiles(numbered: list[tuple[int, str]]) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    tag: str | None = None
    stages: set[str] = set()
    args: dict[str, str | None] = {}
    for number, line in numbered:
        if tag is not None:
            if line.strip() == tag:
                tag = None
            else:
                found[number] = list(dockerfile_hits(line, stages, args))
            continue
        opened_doc = HEREDOC.search(line)
        if opened_doc and DOCKER_HEREDOC.search(line):
            tag, stages, args = opened_doc.group(2), set(), {}
    return found


def scan_text(path: str, text: str) -> list[Hit]:
    if Path(path).name in {"settings.json", "settings.local.json"} and ".claude" in Path(path).parts:
        return settings_hits(path, text)
    hits: list[Hit] = mcp_hits(path, text) if is_mcp(path) else []
    stages: set[str] = set()
    args: dict[str, str | None] = {}
    is_dockerfile = bool(DOCKERFILE.search(path)) and not path.endswith(".md")
    numbered = scanned_lines(path, text)
    written = heredoc_dockerfiles(numbered) if path.endswith((".sh", ".bash")) else {}
    found_on: dict[int, list[str]] = {}
    for number, line in numbered:
        found: list[str] = list(written.get(number, []))
        if is_dockerfile:
            found += dockerfile_hits(line, stages, args)
        found += line_hits(path, line, stages)
        found_on[number] = list(dict.fromkeys(found))
    for start, end, joined in spans(numbered):
        seen = {why for number, _ in numbered[start : end + 1] for why in found_on[number]}
        extra = [why for why in dict.fromkeys(line_hits(path, joined, stages)) if why not in seen]
        found_on[numbered[start][0]] += extra
    if path.endswith(".py"):
        for number, why in inline_script_hits(text):
            found_on.setdefault(number, []).append(why)
    pairs: list[tuple[str, str]] = []
    if CLOUDBUILD.search(path):
        pairs = cloudbuild_pairs(path, text)
    elif WORKFLOW.search(path):
        pairs = list(workflow_pairs(loaded(path, text)))
    for number, why in placed(text, pairs, [why for whys in found_on.values() for why in whys]):
        found_on.setdefault(number, []).append(why)
    for number in sorted(found_on):
        hits += [Hit(path, number, why) for why in found_on[number]]
    return hits


@dataclass(frozen=True)
class Skips:
    paths: frozenset[str]
    hits: list[Hit]


def skip_table(root: Path) -> list[tuple[str, str, object]]:
    found: list[tuple[str, str, object]] = []
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        table = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        tool = cast(dict[str, Any], table.get("tool", {}))
        entries = cast(dict[str, object], cast(dict[str, Any], tool.get("pins", {})).get("skip", {}))
        found += [("pyproject.toml", key, value) for key, value in entries.items()]
    package = root / "package.json"
    if package.exists():
        data = cast(dict[str, Any], json.loads(package.read_text(encoding="utf-8")))
        entries = cast(dict[str, object], cast(dict[str, Any], data.get("pins", {})).get("skip", {}))
        found += [("package.json", key, value) for key, value in entries.items()]
    return found


def skips(root: Path, tracked: list[str]) -> Skips:
    known = set(tracked)
    kept: set[str] = set()
    hits: list[Hit] = []
    for home, entry, reason in skip_table(root):
        lines = (root / home).read_text(encoding="utf-8").splitlines()
        line = next((n for n, text in enumerate(lines, 1) if json.dumps(entry) in text or f"'{entry}'" in text), 1)
        if any(c in entry for c in "*?["):
            hits.append(Hit(home, line, f"skip {entry} is a glob; name each skipped file exactly"))
        elif entry not in known:
            hits.append(Hit(home, line, f"skip {entry} names no tracked file; remove it or name the file exactly"))
        elif not isinstance(reason, str) or not reason.strip():
            hits.append(Hit(home, line, f"skip {entry} gives no reason; say why the file is skipped"))
        else:
            kept.add(entry)
    return Skips(frozenset(kept), hits)


def files(root: Path) -> list[str]:
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, check=False)
    if listed.returncode == 0:
        return sorted(p for p in listed.stdout.split("\0") if p)
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and not SKIPPED_DIRS.intersection(p.relative_to(root).parts)
    )


def scan(root: Path) -> list[Hit]:
    tracked = files(root)
    skipped = skips(root, tracked)
    hits: list[Hit] = list(skipped.hits)
    for relative in tracked:
        if Path(relative).name in LOCKS or relative in skipped.paths:
            continue
        path = root / relative
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hits += scan_text(relative, text)
    configs = {c: (root / c).read_text(encoding="utf-8") for c in dependabot.CONFIGS if c in tracked}
    hits += [Hit(path, line, why) for path, line, why in dependabot.problems(tracked, configs)]
    return hits
