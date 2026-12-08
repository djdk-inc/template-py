import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOTS = ["src", "tests", "evals", "scripts"]
BANNED_SUFFIXES = (".js", ".mjs", ".cjs", ".ts")
ALLOWED_COMMENT = re.compile(r"^#:schema |exception:")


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


def tracked_toml() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.toml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted({line for line in listed.splitlines() if Path(line).is_file()})


def comment_failures(paths: list[str]) -> list[str]:
    return [
        f"{path}:{line}: toml-comments: {comment.strip()[:60]!r} — remove it, or mark it '# exception: <reason>'"
        for path in paths
        for line, comment in toml_comments(Path(path).read_text(encoding="utf-8"))
        if not ALLOWED_COMMENT.search(comment)
    ]


def main(argv: list[str]) -> None:
    failures: list[str] = []
    for root in ROOTS:
        for path in sorted(Path(root).rglob("*")):
            if path.is_file() and path.name.endswith(BANNED_SUFFIXES):
                failures.append(str(path))
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version")
    if not isinstance(version, str) or not version:
        failures.append("pyproject.toml: version missing")
    failures.extend(comment_failures([path for path in argv if path.endswith(".toml")] if argv else tracked_toml()))
    if failures:
        sys.stderr.write("check failed:\n" + "\n".join(f"- {item}" for item in failures) + "\n")
        raise SystemExit(1)
    sys.stdout.write("check passed: Python only, version present in pyproject.toml, no TOML comments\n")


if __name__ == "__main__":
    main(sys.argv[1:])
