import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

LANGUAGE_ROOTS = ("src/", "tests/", "evals/", "scripts/")
NOT_PYTHON = (".js", ".mjs", ".cjs", ".ts")
SRC_LANGUAGES = {"python": (".py", ".pyi", "py.typed")}
SECOND_CONFIG_HOMES = {
    "ruff.toml",
    ".ruff.toml",
    "pyrightconfig.json",
    "pytest.ini",
    "setup.cfg",
    "setup.py",
    "tox.ini",
    "mypy.ini",
    "requirements.txt",
    "lefthook.yml",
    "lefthook.yaml",
    ".pre-commit-config.yaml",
}
NOT_TOML = (".ini", ".cfg", ".conf", ".xml", ".properties")
TOOL_YAML = re.compile(r"^(sgconfig\.yml|rules/[^/]+\.yml|tools/semgrep\.yml|\.github/.+\.ya?ml)$")
DATA = (".jsonl", ".csv", ".tsv", ".parquet", ".sqlite", ".sqlite3", ".db", ".pkl", ".pickle", ".npy", ".npz", ".h5")
DATA_HOMES = ("tests/", "evals/")
BACKUP = re.compile(r"(\.(bak|orig|old|swp)$|~$|\.bak\.|(^|/)backups?/|\.(zip|tar|tgz|gz|bz2|xz|7z|rar)$)")
DOCS = re.compile(r"(\.md$|^LICENSE$|^docs/)")
TESTS = re.compile(r"^(tests|evals)/")
NEEDS_HISTORY = ("scripts/", "rules/")
ALLOWED_COMMENT = re.compile(r"^#:schema |exception:")
PLACEHOLDER = re.compile(r"<[A-Z][^<>\n]{2,}>")
CODE = re.compile(r"^```.*?^```|`[^`\n]+`", flags=re.MULTILINE | re.DOTALL)
TEMPLATE = "template-py"
DEVTOOLS = "devtools/"


def git(root: Path, args: list[str]) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def tracked(root: Path) -> list[str]:
    listed = git(root, ["ls-files", "--cached", "--others", "--exclude-standard"])
    return sorted({line for line in listed.splitlines() if (root / line).is_file()})


def string_end(text: str, start: int) -> int:
    quote = text[start : start + 3] if text[start : start + 3] in ('"""', "'''") else text[start]
    index = start + len(quote)
    while index < len(text) and not text.startswith(quote, index):
        if len(quote) == 1 and text[index] == "\n":
            return index
        index += 2 if quote[0] == '"' and text[index] == "\\" else 1
    index += len(quote)
    while len(quote) == 3 and index < len(text) and text[index] == quote[0]:
        index += 1
    return min(index, len(text))


class Rule(StrEnum):
    VERSION_MISSING = "version-missing"
    TOML_COMMENTS = "toml-comments"
    PYTHON_ONLY = "python-only"
    SRC_LAYOUT = "src-layout"
    SECOND_CONFIG_HOME = "second-config-home"
    CONFIG_IS_TOML = "config-is-toml"
    DATA_BUNDLED = "data-bundled"
    FILE_TOO_BIG = "file-too-big"
    BACKUP_COPY = "backup-copy"
    CLAUDE_SHIM = "claude-shim"
    PLACEHOLDER = "placeholder"
    DIFF_UNREADABLE = "diff-unreadable"
    SRC_WITHOUT_REASON = "src-without-reason"
    NEW_FILE_WITHOUT_HISTORY = "new-file-without-history"
    DOCS_ONLY_BUMP = "docs-only-bump"
    DEVTOOLS_COPIED = "devtools-copied"


GUIDANCE = {
    Rule.VERSION_MISSING: "pyproject.toml has no project version",
    Rule.TOML_COMMENTS: "remove the comment, or mark it '# exception: <reason>'",
    Rule.PYTHON_ONLY: "Python only",
    Rule.SRC_LAYOUT: "src/ holds code only, one folder per language (src/python/...)",
    Rule.SECOND_CONFIG_HOME: "a second config home; tool config lives in pyproject.toml, hooks in lefthook.toml",
    Rule.CONFIG_IS_TOML: "human-edited config is TOML (YAML only where a tool requires it)",
    Rule.DATA_BUNDLED: "data is pointed to, never bundled; keep it in its own home and reference its path",
    Rule.FILE_TOO_BIG: "over repo.max_file_bytes (budgets.toml); point to data, never bundle",
    Rule.BACKUP_COPY: "a backup is a git commit, never a copy in the tree",
    Rule.CLAUDE_SHIM: "must be the one line '@AGENTS.md', which imports the rules so the auto-mode reviewer reads them",
    Rule.PLACEHOLDER: "unreplaced placeholder",
    Rule.DIFF_UNREADABLE: "cannot read the diff; fetch the base and push again",
    Rule.SRC_WITHOUT_REASON: "src/ changed without PRODUCT.md (behavior) or HISTORY.md (reason) in the same change",
    Rule.NEW_FILE_WITHOUT_HISTORY: "new scripts/ or rules/ file without a HISTORY.md section saying why",
    Rule.DOCS_ONLY_BUMP: "a docs- or test-only change bumps the version; it moves only at release",
    Rule.DEVTOOLS_COPIED: "devtools/ is template-py's own toolchain, installed from template-py; delete the copy",
}


@dataclass(frozen=True)
class Failure:
    rule: Rule
    path: str
    line: int = 0
    found: str = ""

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        found = f" ({self.found})" if self.found else ""
        return f"{where}: {self.rule}: {GUIDANCE[self.rule]}{found}"


def toml_comments(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    index = 0
    while index < len(text):
        if text[index] in "\"'":
            index = string_end(text, index)
        elif text[index] == "#":
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            found.append((text.count("\n", 0, index) + 1, text[index:end]))
            index = end
        else:
            index += 1
    return found


def comment_failures(root: Path, paths: list[str]) -> list[Failure]:
    return [
        Failure(Rule.TOML_COMMENTS, path, line, comment.strip()[:60])
        for path in paths
        if path.endswith(".toml")
        for line, comment in toml_comments((root / path).read_text(encoding="utf-8"))
        if not ALLOWED_COMMENT.search(comment)
    ]


def layout_failures(paths: list[str]) -> list[Failure]:
    found: list[Failure] = []
    for path in paths:
        if path.startswith(LANGUAGE_ROOTS) and path.endswith(NOT_PYTHON):
            found.append(Failure(Rule.PYTHON_ONLY, path))
        parts = path.split("/")
        if parts[0] != "src":
            continue
        suffixes = SRC_LANGUAGES.get(parts[1]) if len(parts) > 2 else None
        if suffixes is None or not path.endswith(suffixes):
            found.append(Failure(Rule.SRC_LAYOUT, path))
    return found


def config_failures(paths: list[str]) -> list[Failure]:
    found: list[Failure] = []
    for path in paths:
        if path in SECOND_CONFIG_HOMES:
            found.append(Failure(Rule.SECOND_CONFIG_HOME, path))
        elif path.endswith(NOT_TOML) or (path.endswith((".yml", ".yaml")) and not TOOL_YAML.match(path)):
            found.append(Failure(Rule.CONFIG_IS_TOML, path))
    return found


def data_failures(root: Path, paths: list[str], limit: int) -> list[Failure]:
    found: list[Failure] = []
    for path in paths:
        if path.endswith(DATA) and not path.startswith(DATA_HOMES):
            found.append(Failure(Rule.DATA_BUNDLED, path))
        elif path != "uv.lock" and (size := (root / path).stat().st_size) > limit:
            found.append(Failure(Rule.FILE_TOO_BIG, path, found=f"{size} > {limit} bytes"))
    return found


def backup_failures(paths: list[str]) -> list[Failure]:
    return [Failure(Rule.BACKUP_COPY, path) for path in paths if BACKUP.search(path)]


def shim_failures(root: Path) -> list[Failure]:
    shim = root / "CLAUDE.md"
    lines = [line for line in shim.read_text(encoding="utf-8").splitlines() if line.strip()] if shim.is_file() else []
    return [] if lines == ["@AGENTS.md"] else [Failure(Rule.CLAUDE_SHIM, "CLAUDE.md")]


def placeholder_failures(root: Path, paths: list[str], name: str) -> list[Failure]:
    if name == TEMPLATE:
        return []
    return [
        Failure(Rule.PLACEHOLDER, path, found=found)
        for path in paths
        if path.endswith(".md") or path in ("LICENSE", "pyproject.toml")
        for found in PLACEHOLDER.findall(CODE.sub("", (root / path).read_text(encoding="utf-8")))
    ]


def devtools_failures(paths: list[str], name: str) -> list[Failure]:
    copied = name != TEMPLATE and any(path.startswith(DEVTOOLS) for path in paths)
    return [Failure(Rule.DEVTOOLS_COPIED, DEVTOOLS)] if copied else []


def version_at(root: Path, ref: str | None) -> str:
    text = git(root, ["show", f"{ref}:pyproject.toml"]) if ref else (root / "pyproject.toml").read_text("utf-8")
    return str(tomllib.loads(text)["project"]["version"])


def changes(root: Path, base: str, head: str) -> tuple[dict[str, str], bool]:
    start = git(root, ["merge-base", base, head]).strip()
    if head == "HEAD":
        listed = git(root, ["diff", "--name-status", start])
        untracked = git(root, ["ls-files", "--others", "--exclude-standard"]).splitlines()
        after = version_at(root, None)
    else:
        listed = git(root, ["diff", "--name-status", start, head])
        untracked = []
        after = version_at(root, head)
    status = {line.split("\t")[-1]: line[0] for line in listed.splitlines() if line}
    status |= {path: "A" for path in untracked}
    return status, version_at(root, start) != after


def diff_failures(root: Path, spec: str) -> list[Failure]:
    base, head = spec.split("...", 1)
    try:
        status, bumped = changes(root, base, head)
    except RuntimeError as error:
        return [Failure(Rule.DIFF_UNREADABLE, spec, found=str(error))]
    paths = set(status)
    found: list[Failure] = []
    if any(path.startswith("src/") for path in paths) and not paths & {
        "PRODUCT.md",
        "HISTORY.md",
    }:
        found.append(Failure(Rule.SRC_WITHOUT_REASON, spec))
    added = sorted(path for path, code in status.items() if code == "A" and path.startswith(NEEDS_HISTORY))
    if added and "HISTORY.md" not in paths:
        found += [Failure(Rule.NEW_FILE_WITHOUT_HISTORY, path) for path in added]
    others = paths - {"pyproject.toml", "uv.lock"}
    if bumped and others and all(DOCS.search(path) or TESTS.search(path) for path in others):
        found.append(Failure(Rule.DOCS_ONLY_BUMP, spec))
    return found


def failures(root: Path, argv: list[str]) -> tuple[list[str], list[Failure]]:
    specs = [argv[index + 1] for index, arg in enumerate(argv) if arg == "--diff" and index + 1 < len(argv)]
    named = [arg for index, arg in enumerate(argv) if arg != "--diff" and (index == 0 or argv[index - 1] != "--diff")]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    everything = tracked(root)
    paths = [path for path in everything if not path.startswith(DEVTOOLS)]
    named = [path for path in named if not path.startswith(DEVTOOLS)]
    limit = int(tomllib.loads((root / "budgets.toml").read_text(encoding="utf-8"))["repo"]["max_file_bytes"])
    found = [] if str(project.get("version") or "") else [Failure(Rule.VERSION_MISSING, "pyproject.toml")]
    found += comment_failures(root, named or paths)
    found += layout_failures(paths) + config_failures(paths) + data_failures(root, paths, limit)
    found += backup_failures(paths) + shim_failures(root) + placeholder_failures(root, paths, project["name"])
    found += devtools_failures(everything, project["name"])
    for spec in specs:
        found += diff_failures(root, spec)
    return paths, found


def main(argv: list[str]) -> None:
    paths, found = failures(Path.cwd(), argv)
    if found:
        sys.stderr.write("check failed:\n" + "\n".join(f"- {item}" for item in found) + "\n")
        raise SystemExit(1)
    sys.stdout.write(f"check passed: {len(paths)} files\n")


if __name__ == "__main__":
    main(sys.argv[1:])
