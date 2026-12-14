"""FR-8 and FR-9: an unlocked install, a tag-only image or Action, or a moving git ref fails, naming file and line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mirror import main
from mirror.pins import scan, scan_text

SHA = "8e8c483db84b4bee98b60c0593521ed34d9990e8"
DIGEST = "python:3.12-slim@sha256:" + "a" * 64

BANNED = [
    ("setup.sh", "curl -LsSf https://astral.sh/uv/install.sh | sh", "pipes a download into a shell"),
    ("Dockerfile", "RUN wget -qO- https://x.example/i.sh | bash", "pipes a download into a shell"),
    ("build.sh", "pip install requests", "pip install without --require-hashes"),
    ("build.sh", "pip install -r requirements.txt", "pip install -r without --require-hashes"),
    ("hook.ts", 'const cmd = "uv run --with pytest pytest"', "uv run --with"),
    ("x.py", 'subprocess.run(["uv", "run", "--with", "inspect-ai", "x"])', "uv run --with"),
    ("build.sh", "uvx ruff check .", "uvx ruff runs whatever version is newest"),
    ("build.sh", "bunx prettier --write .", "bunx prettier runs whatever version is newest"),
    ("build.sh", "npx tsc -p .", "npx tsc runs whatever version is newest"),
    ("build.sh", "uvx --from git+ssh://git@github.com/djdk-inc/development land x", "moving git ref"),
    ("gate.py", '"uv tool install --force git+https://github.com/djdk-inc/development"', "moving git ref"),
    ("gate.py", '"uv tool install --force git+https://github.com/djdk-inc/development@main"', "moving git ref"),
    (
        "gate.py",
        '"uv tool install git+https://github.com/djdk-inc/template-py@main#subdirectory=devtools"',
        "moving git ref",
    ),
    ("Dockerfile", "FROM python:3.12-slim", "image python:3.12-slim is not pinned by digest"),
    ("Dockerfile", "COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/", "floats on :latest"),
    ("ci.yml", "      - uses: actions/checkout@v4", "action actions/checkout@v4 is not pinned"),
    ("compose.yaml", "    image: redis:7", "image redis:7 is not pinned by digest"),
    ("run.sh", "docker run --rm alpine echo hi", "image alpine is not pinned by digest"),
]

PINNED = [
    ("setup.sh", 'curl -fsSL -o uv.tgz https://x.example/uv.tgz && echo "$sum  uv.tgz" | sha256sum -c'),
    ("build.sh", "pip install --require-hashes -r requirements.txt"),
    ("build.sh", "uvx ruff==0.15.1 check ."),
    ("build.sh", "bunx prettier@3.4.2 --write ."),
    ("gate.py", f'"uv tool install --force git+https://github.com/djdk-inc/development@{SHA}"'),
    ("gate.py", '"uv tool install --force git+https://github.com/djdk-inc/development@v0.2.0"'),
    ("gate.py", f'"uv tool install git+https://github.com/djdk-inc/template-py@{SHA}#subdirectory=devtools"'),
    ("Dockerfile", f"FROM {DIGEST} AS build"),
    ("ci.yml", f"      - uses: actions/checkout@{SHA}"),
    ("ci.yml", "      - uses: ./.github/actions/local"),
    ("deploy.toml", 'image = "us-central1-docker.pkg.dev/djdk-inc/medbot/medbot:latest"'),
    ("cloud.py", '"--set-secrets", "TOKEN=CLAUDE_CODE_OAUTH_TOKEN:latest"'),
    ("x.py", "uv run pytest -q"),
]


JUDGED = [
    ("A", "build.sh", "uvx ruff>=0.5 check .", "uvx ruff>=0.5 runs whatever version is newest"),
    ("A", "build.sh", "uvx 'ruff>=0.5' check .", "uvx ruff>=0.5 runs whatever version is newest"),
    ("A", "build.sh", "uvx --from 'black>=24' black .", "uvx black>=24 runs whatever version is newest"),
    ("A", "build.sh", "pipx run --spec 'black>=24' black", "pipx run black>=24 runs whatever version is newest"),
    ("A", "build.sh", "npx -y prettier@^3.3.3", "npx prettier@^3.3.3 runs whatever version is newest"),
    ("A", "build.sh", "uv tool install ruff==0.5.0 --with 'httpx>=0.1'", "--with httpx>=0.1 installs whatever"),
    ("A", "build.sh", "npx prettier@3.3 --check .", "npx prettier@3.3 runs whatever version is newest"),
    ("A", "build.sh", "uvx ruff==0.5.* check", "uvx ruff==0.5.* runs whatever version is newest"),
    ("A", "x.py", 'subprocess.run(["uv", "run", "--with", "inspect-ai", "x"])', "uv run --with inspect-ai"),
    ("B", "build.sh", "pip install requests  # --require-hashes", "pip install without --require-hashes"),
    ("B", "build.sh", "pip install -r req.txt  # TODO add --require-hashes", "pip install -r without --require-hashes"),
    ("C", "Dockerfile", "FROM node:20@sha256:abc123", "image node:20@sha256:abc123 has no full digest"),
    ("C", "ci.yml", "    container: python:3.12-slim", "image python:3.12-slim is not pinned by digest"),
    ("C", "ci.yml", "      image: postgres:16", "image postgres:16 is not pinned by digest"),
    ("C", "app.Dockerfile", "FROM python:3.12-slim", "image python:3.12-slim is not pinned by digest"),
    ("C", "Containerfile.dev", "FROM python:3.12-slim", "image python:3.12-slim is not pinned by digest"),
    ("C", "Dockerfile", "COPY --from=ghcr.io/astral-sh/uv:0.5.0 /uv /bin/", "image ghcr.io/astral-sh/uv:0.5.0 is not"),
    ("D", "setup.sh", "curl -fsSL https://x.example/get.py | python3 -", "pipes a download into python3"),
    ("D", "setup.sh", "curl -fsSL https://x.example/get.py | sudo -E python3", "pipes a download into python3"),
    ("D", "setup.sh", "wget -qO- https://x.example/i.js | env FOO=1 node", "pipes a download into node"),
    ("D", "setup.sh", "curl -fsSL https://x.example/i.sh | tee i.sh | sh", "pipes a download into a shell"),
    ("D", "setup.sh", "curl -fsSL https://x.example/i.sh | sudo -E bash -s -- --yes", "pipes a download into a shell"),
    ("D", "setup.sh", "curl -fsSL https://x.example/i.pl | perl", "pipes a download into perl"),
    ("D", "setup.sh", "bash <(curl -fsSL https://x.example/i.sh)", "runs a download unchecked"),
    ("D", "setup.sh", 'sh -c "$(curl -fsSL https://x.example/i.sh)"', "runs a download unchecked"),
    ("D", "setup.sh", "bun x prettier --write .", "bun x prettier runs whatever version is newest"),
    ("D", "setup.sh", "npm exec -- prettier --write .", "npm exec prettier runs whatever version is newest"),
    ("D", "setup.sh", "npm install -g prettier", "npm install prettier runs whatever version is newest"),
    ("D", "setup.sh", "npm i -g @anthropic-ai/claude-code", "npm i @anthropic-ai/claude-code runs whatever"),
    ("D", "setup.sh", "pnpm dlx create-vite", "pnpm dlx create-vite runs whatever version is newest"),
    ("D", "setup.sh", "yarn dlx cowsay", "yarn dlx cowsay runs whatever version is newest"),
    ("D", "setup.sh", "uv run --with-requirements req.txt python x.py", "uv run --with-requirements installs outside"),
    ("D", "setup.sh", "python3 -m pip install requests", "pip install without --require-hashes"),
    ("D", "setup.sh", "python -m pip install -r req.txt", "pip install -r without --require-hashes"),
    ("G", "ci.yml", f"      - uses: actions/checkout@{'0' * 40}", "names the all-zero SHA"),
]

JUDGED_PINNED = [
    ("A", "build.sh", "uvx ruff==0.5.0 check ."),
    ("A", "build.sh", "uvx --from 'black==24.8.0' black ."),
    ("A", "build.sh", "pipx run --spec black==24.8.0 black"),
    ("A", "build.sh", "npx -y prettier@3.3.3 --check ."),
    ("A", "build.sh", "npx -p typescript@5.4.5 tsc -p ."),
    ("A", "build.sh", "uv tool install ruff==0.5.0 --with httpx==0.28.1"),
    ("A", "x.py", 'subprocess.run(["uv", "run", "--with", "numpy==2.5.5", "python", "x.py"])'),
    ("B", "build.sh", "pip install --require-hashes -r req.txt  # hashed"),
    ("C", "ci.yml", "    container:"),
    ("C", "ci.yml", "    container: ${{ matrix.image }}"),
    ("D", "setup.sh", "curl -fsSL https://x.example/api | python3 -c 'import json, sys; print(json.load(sys.stdin))'"),
    ("D", "setup.sh", "curl -fsSL https://x.example/api | python3 -m json.tool"),
    ("D", "setup.sh", 'curl -fsSL -o get.py https://x.example/get.py && echo "$sum  get.py" | sha256sum -c'),
    ("D", "setup.sh", "npm install --save-dev prettier"),
    ("D", "setup.sh", "npm install -g prettier@3.3.3"),
    ("D", "setup.sh", "bun x prettier@3.3.3 --write ."),
]


@pytest.mark.parametrize(
    ("letter", "path", "line", "why"), JUDGED, ids=[f"{x}:{line[:40]}" for x, _, line, _ in JUDGED]
)
def test_each_form_the_judge_found_is_named_with_file_and_line(letter: str, path: str, line: str, why: str) -> None:
    hits = scan_text(path, f"first line\n{line}\n")
    assert {h.line for h in hits} == {2}, letter
    assert any(why in h.why for h in hits), [h.why for h in hits]


@pytest.mark.parametrize(
    ("letter", "path", "line"), JUDGED_PINNED, ids=[f"{x}:{line[:40]}" for x, _, line in JUDGED_PINNED]
)
def test_the_pinned_look_alikes_of_the_judged_forms_pass(letter: str, path: str, line: str) -> None:
    assert scan_text(path, line + "\n") == [], letter


def test_a_backslash_continuation_is_read_joined_and_named_at_its_first_line() -> None:
    text = "set -eu\ncurl -fsSL https://x.example/i.sh \\\n  | sh\n"
    assert [(h.line, h.why[:26]) for h in scan_text("setup.sh", text)] == [(2, "pipes a download into a sh")]


def test_a_runner_list_split_across_lines_is_read_joined_and_named_at_its_first_line() -> None:
    text = 'import subprocess\nsubprocess.run(\n    [\n        "npx",\n        "eslint",\n    ],\n    check=True,\n)\n'
    assert [(h.line, h.why[:10]) for h in scan_text("lint.py", text)] == [(2, "npx eslint")]
    pinned = text.replace('"eslint"', '"eslint@9.10.0"')
    assert scan_text("lint.py", pinned) == []


def test_a_tilde_fence_in_markdown_is_read_like_a_backtick_fence() -> None:
    text = "Never `uvx ruff`.\n\n~~~sh\nuvx ruff check\n```\nnot a close\n~~~\nuvx ruff check\n"
    assert [h.line for h in scan_text("README.md", text)] == [4]


def test_a_build_arg_image_is_checked_through_its_default() -> None:
    pinned = f"ARG BASE={DIGEST}\nFROM ${{BASE}}\n"
    assert scan_text("Dockerfile", pinned) == []
    floating = "ARG BASE=python:3.12-slim\nFROM $BASE AS build\nFROM build\n"
    assert [(h.line, h.why) for h in scan_text("Dockerfile", floating)] == [
        (2, "image python:3.12-slim is not pinned by digest (@sha256:...)")
    ]
    bare = "ARG BASE\nFROM ${BASE}\n"
    assert [h.line for h in scan_text("Dockerfile", bare)] == [2]
    assert "no default" in scan_text("Dockerfile", bare)[0].why
    tagged = "ARG VERSION=3.12\nFROM python:${VERSION}-slim\n"
    assert "python:3.12-slim" in scan_text("Dockerfile", tagged)[0].why


def test_copy_from_names_an_unpinned_image_but_not_a_stage_or_an_index() -> None:
    stages = f"FROM {DIGEST} AS build\nFROM {DIGEST}\nCOPY --from=build /a /a\nCOPY --from=0 /b /b\n"
    assert scan_text("Dockerfile", stages) == []
    pinned = f"FROM {DIGEST}\nCOPY --from=ghcr.io/astral-sh/uv:0.5.0@sha256:{'b' * 64} /uv /bin/\n"
    assert scan_text("Dockerfile", pinned) == []


def test_a_workflow_container_mapping_and_service_image_need_a_digest() -> None:
    text = (
        "jobs:\n  t:\n    container:\n      image: python:3.12\n    services:\n      db:\n"
        f"        image: postgres:16@sha256:{'c' * 64}\n      cache:\n        image: redis:7\n"
    )
    assert [h.line for h in scan_text(".github/workflows/t.yml", text)] == [4, 9]


def test_settings_flag_an_allow_rule_for_each_other_runner_but_not_a_pinned_one() -> None:
    allow = [
        "Bash(bun x:*)",
        "Bash(npm exec:*)",
        "Bash(python3 -m pip install:*)",
        "Bash(npm i -g:*)",
        "Bash(pnpm dlx *)",
        "Bash(uv run --with-requirements:*)",
        "Bash(curl * | python3 -)",
        "Bash(npx prettier@3.3.3 *)",
        "Bash(uv run pytest:*)",
    ]
    text = json.dumps({"permissions": {"allow": allow}}, indent=2)
    hits = scan_text(".claude/settings.json", text)
    assert [h.line for h in hits] == [4, 5, 6, 7, 8, 9, 10]
    assert "download" in hits[-1].why


def test_an_mcp_server_started_by_a_runner_needs_an_exact_version() -> None:
    servers = {
        "mcpServers": {
            "loose": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
            "pinned": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github@2025.4.8"]},
            "bun": {"command": "bun", "args": ["x", "mcp-remote"]},
            "py": {"command": "uvx", "args": ["mcp-server-fetch==2025.4.7"]},
            "local": {"command": "node", "args": ["server.js"]},
        }
    }
    text = json.dumps(servers, indent=2)
    for path in (".mcp.json", "tools/.mcp.json", ".claude/mcp.json"):
        hits = scan_text(path, text)
        assert sorted(h.why.split(":")[0] for h in hits) == ["MCP server bun", "MCP server loose"], path
    assert scan_text("notes/mcp.json", text) == []


@pytest.mark.parametrize(("path", "line", "why"), BANNED, ids=[f"{p}:{w}" for p, _, w in BANNED])
def test_each_banned_form_is_named_with_file_and_line(path: str, line: str, why: str) -> None:
    hits = scan_text(path, f"first line\n{line}\n")
    assert {h.line for h in hits} == {2}
    assert any(why in h.why for h in hits)
    assert str(hits[0]).startswith(f"{path}:2: ")


@pytest.mark.parametrize(("path", "line"), PINNED, ids=[p + ":" + line[:30] for p, line in PINNED])
def test_pinned_and_locked_forms_pass(path: str, line: str) -> None:
    assert scan_text(path, line + "\n") == []


def test_a_later_stage_built_from_an_earlier_one_passes() -> None:
    assert scan_text("Dockerfile", f"FROM {DIGEST} AS build\nFROM build\n") == []


def test_markdown_is_read_in_its_fenced_blocks_only() -> None:
    text = "Never `curl | sh` or `uvx ruff`.\n\n```sh\nuvx ruff check\n```\n"
    assert [(h.line, h.why[:8]) for h in scan_text("README.md", text)] == [(4, "uvx ruff")]


def test_settings_flag_allow_rules_and_hook_commands_but_not_deny_or_ask() -> None:
    settings = {
        "permissions": {
            "allow": ["Bash(bunx *)", "Bash(uv run pytest *)"],
            "deny": ["Bash(uvx *)"],
            "ask": ["Bash(pip install *)"],
        },
        "hooks": {
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": "uv tool run --from git+https://github.com/djdk-inc/development autonomy hook stop",
                        }
                    ]
                }
            ]
        },
    }
    text = json.dumps(settings, indent=2)
    hits = scan_text(".claude/settings.json", text)
    assert sorted(h.why.split(" ")[0] for h in hits) == ["allow", "uv"]
    assert all(h.line > 1 for h in hits)


def test_a_repo_skips_a_path_only_with_a_reason_and_lock_files_are_left_to_mirror_check(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "cases.toml").write_text('command = "uvx ruff"\n')
    (tmp_path / "uv.lock").write_text('source = { git = "git+https://x/y" }\n')
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "dependabot.yml").write_text(
        'version: 2\nupdates:\n  - package-ecosystem: "uv"\n    directory: "/"\n    cooldown:\n      default-days: 7\n'
    )
    (tmp_path / "build.sh").write_text("bunx tsc\n")
    assert sorted(h.path for h in scan(tmp_path)) == ["build.sh", "tests/cases.toml"]
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pins.skip]\n"tests/cases.toml" = "permission cases name banned commands"\n'
    )
    assert [h.path for h in scan(tmp_path)] == ["build.sh"]


@pytest.mark.parametrize(
    ("entry", "reason", "why"),
    [
        ("tests/*", "cases", "is a glob"),
        ("tests/cases.tom?", "cases", "is a glob"),
        ("tests/gone.toml", "cases", "names no tracked file"),
        ("tests/cases.toml", "  ", "gives no reason"),
    ],
)
def test_a_glob_a_missing_file_or_an_empty_reason_is_itself_a_hit_and_skips_nothing(
    tmp_path: Path, entry: str, reason: str, why: str
) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "cases.toml").write_text('command = "uvx ruff"\n')
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "x"\n\n[tool.pins.skip]\n"{entry}" = "{reason}"\n')
    hits = scan(tmp_path)
    assert sorted((h.path, h.line) for h in hits) == [("pyproject.toml", 5), ("tests/cases.toml", 1)]
    assert any(why in h.why and entry in h.why for h in hits)


def test_a_package_json_skip_entry_is_held_to_the_same_rule(tmp_path: Path) -> None:
    (tmp_path / "build.sh").write_text("bunx tsc\n")
    (tmp_path / "package.json").write_text(json.dumps({"pins": {"skip": {"build.sh": "", "*.ts": "x"}}}, indent=2))
    assert sorted(h.why.split(" ")[-1] for h in scan(tmp_path) if h.path == "package.json") == ["exactly", "skipped"]


def test_the_cli_is_red_on_a_hit_and_green_on_none(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "build.sh").write_text("npx prettier\n")
    assert main(["pins", str(tmp_path)]) == 1
    assert "build.sh:1:" in capsys.readouterr().out
    (tmp_path / "build.sh").write_text("npx prettier@3.4.2\n")
    assert main(["pins", str(tmp_path)]) == 0


def test_settings_flag_an_allow_rule_that_pipes_a_download_into_a_shell() -> None:
    allow = ["Bash(curl * | sh)", "Bash(wget -qO- https://x | sudo bash)", "Bash(curl -fsSLo f https://x)"]
    text = json.dumps({"permissions": {"allow": allow}}, indent=2)
    assert [h.line for h in scan_text(".claude/settings.json", text)] == [4, 5]


LAST_ROUND = [
    ("1", "build.sh", "uv --quiet run --with requests x.py", "uv run --with requests installs whatever"),
    ("1", "build.sh", "uv --directory app run --with requests x.py", "uv run --with requests installs whatever"),
    ("1", "build.sh", "pip --quiet install requests", "pip install without --require-hashes"),
    ("1", "build.sh", "npm --prefix . exec cowsay", "npm exec cowsay runs whatever version is newest"),
    ("1", "build.sh", "npm -g install cowsay", "npm install cowsay runs whatever version is newest"),
    ("2", "build.sh", "pip3.12 install requests", "pip install without --require-hashes"),
    ("2", "build.sh", "pip3 install requests", "pip install without --require-hashes"),
    ("2", "x.py", 'pip.main(["install", "evil"])', "pip install without --require-hashes"),
    ("3", "build.sh", "pip install evil && pip install --require-hashes -r r.txt", "pip install without --require"),
    ("3", "build.sh", "pip install x --require-hashes-not", "pip install without --require-hashes"),
    ("4", "build.sh", "npm install --location=global cowsay", "npm install cowsay runs whatever version is newest"),
    ("4", "build.sh", "npm i --location global cowsay", "npm i cowsay runs whatever version is newest"),
    ("4", "build.sh", "bun add -g cowsay", "bun add cowsay runs whatever version is newest"),
    ("4", "build.sh", "bun add --global cowsay", "bun add cowsay runs whatever version is newest"),
    ("4", "build.sh", "npm create vite", "npm create vite runs whatever version is newest"),
    ("4", "build.sh", "npm init vite@latest my-app", "npm init vite@latest runs whatever version is newest"),
    ("4", "build.sh", "yarn create next-app", "yarn create next-app runs whatever version is newest"),
    ("4", "build.sh", "pnpm create vite", "pnpm create vite runs whatever version is newest"),
    ("5", "setup.sh", "curl -fsSL https://x.example/i.sh |& bash", "pipes a download into a shell"),
    ("5", "setup.sh", "bash < <(curl -fsSL https://x.example/i.sh)", "runs a download unchecked"),
    ("5", "setup.sh", 'bash -c "`curl -fsSL https://x.example/i.sh`"', "runs a download unchecked"),
    ("7", "compose.yaml", '    image: "${DB_IMAGE:-postgres:16}"', "image postgres:16 is not pinned by digest"),
    ("7", "compose.yaml", "    image: ${DB_IMAGE-redis:7}", "image redis:7 is not pinned by digest"),
    ("9", "Dockerfile", "ADD https://x.example/tool.tgz /opt/", "ADD https://x.example/tool.tgz has no --checksum"),
    ("9", "Dockerfile", "RUN --mount=type=bind,from=node:20,source=/x,target=/x true", "image node:20 is not pinned"),
]

LAST_ROUND_PINNED = [
    ("1", "build.sh", "uv --quiet run --frozen pytest"),
    ("1", "build.sh", "pip --quiet install --require-hashes -r r.txt"),
    ("1", "build.sh", "npm --prefix . exec cowsay@1.6.0"),
    ("2", "x.py", 'pip.main(["install", "--require-hashes", "-r", "r.txt"])'),
    ("3", "build.sh", "pip install --require-hashes -r r.txt && pip install --require-hashes -r s.txt"),
    ("4", "build.sh", "npm install --location=global cowsay@1.6.0"),
    ("4", "build.sh", "bun add -g cowsay@1.6.0"),
    ("4", "build.sh", "bun add -d typescript"),
    ("4", "build.sh", "npm create vite@5.5.0 my-app"),
    ("4", "build.sh", "npm init -y"),
    ("4", "build.sh", "npm init"),
    ("4", "build.sh", "npm install"),
    ("4", "build.sh", "bun add"),
    ("7", "compose.yaml", f'    image: "${{DB_IMAGE:-postgres:16@sha256:{"d" * 64}}}"'),
    ("7", "compose.yaml", "    image: ${DB_IMAGE}"),
    ("9", "Dockerfile", f"ADD --checksum=sha256:{'e' * 64} https://x.example/tool.tgz /opt/"),
    ("9", "Dockerfile", "ADD src/ /app/"),
]


@pytest.mark.parametrize(
    ("item", "path", "line", "why"), LAST_ROUND, ids=[f"{x}:{line[:40]}" for x, _, line, _ in LAST_ROUND]
)
def test_each_form_the_last_round_found_is_named_with_file_and_line(item: str, path: str, line: str, why: str) -> None:
    hits = scan_text(path, f"first line\n{line}\n")
    assert {h.line for h in hits} == {2}, item
    assert any(why in h.why for h in hits), [h.why for h in hits]


@pytest.mark.parametrize(
    ("item", "path", "line"), LAST_ROUND_PINNED, ids=[f"{x}:{line[:40]}" for x, _, line in LAST_ROUND_PINNED]
)
def test_the_pinned_look_alikes_of_the_last_round_pass(item: str, path: str, line: str) -> None:
    assert scan_text(path, line + "\n") == [], item


INLINE = """#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "typer==0.29.3",
#   "requests>=2",
#   "pyobjc-framework-Vision==13.1; sys_platform == 'darwin'",
#   "rich",
# ]
# ///
import typer
"""


def test_inline_script_metadata_needs_an_exact_version_for_each_dependency() -> None:
    hits = scan_text("tools/x.py", INLINE)
    assert [(h.line, h.why.split(" ")[3]) for h in hits] == [(6, "requests>=2"), (8, "rich")]
    pinned = INLINE.replace('"requests>=2"', '"requests==2.34.2"').replace('"rich"', '"rich==14.0.0"')
    assert scan_text("tools/x.py", pinned) == []
    assert scan_text("tools/notes.md", INLINE) == []


def test_each_cloud_build_step_image_needs_a_digest() -> None:
    steps = {
        "steps": [
            {"name": "gcr.io/cloud-builders/docker", "args": ["build", "."]},
            {"name": f"gcr.io/cloud-builders/gcloud@sha256:{'f' * 64}", "args": ["run"]},
        ],
        "images": ["${_IMAGE}"],
    }
    text = json.dumps(steps, indent=2)
    for path in ("cloudbuild.json", "deploy/cloudbuild.json"):
        hits = scan_text(path, text)
        assert [(h.line, h.why) for h in hits] == [
            (4, "image gcr.io/cloud-builders/docker is not pinned by digest (@sha256:...)")
        ], path
    yaml_text = "steps:\n- name: gcr.io/cloud-builders/docker\n  args: [build, .]\n- name: 'ubuntu'\n"
    for path in ("cloudbuild.yaml", "deploy/cloudbuild-prod.yml"):
        assert [h.line for h in scan_text(path, yaml_text)] == [2, 4], path
    assert [h.line for h in scan_text("cloudbuild.json", '{"steps": [{"name": "${_BUILDER}"}]}')] == []


def test_a_workflow_in_flow_style_is_read_as_yaml() -> None:
    text = (
        "on: push\njobs:\n  t:\n    runs-on: ubuntu-latest\n    container: {image: python:3.12}\n"
        "    services: {db: {image: postgres:16}}\n"
        "    steps: [{uses: actions/checkout@v4}, {uses: ./.github/actions/x}]\n"
    )
    hits = scan_text(".github/workflows/ci.yml", text)
    assert sorted((h.line, h.why.split(" ")[1]) for h in hits) == [
        (5, "python:3.12"),
        (6, "postgres:16"),
        (7, "actions/checkout@v4"),
    ]
    block = "jobs:\n  t:\n    steps:\n      - uses: actions/checkout@v4\n"
    assert [h.line for h in scan_text(".github/workflows/ci.yml", block)] == [4]
    pinned = text.replace("python:3.12", f"python:3.12@sha256:{'a' * 64}").replace(
        "postgres:16", f"postgres:16@sha256:{'b' * 64}"
    )
    assert [h.line for h in scan_text(".github/workflows/ci.yml", pinned.replace("@v4", f"@{SHA}"))] == []


@pytest.mark.parametrize(
    "rule",
    [
        "Bash(uv *)",
        "Bash(uv:*)",
        "Bash(uv tool:*)",
        "Bash(uv tool *)",
        "Bash(uv run *)",
        "Bash(uv run:*)",
        "Bash(bun *)",
        "Bash(npm *)",
        "Bash(pip *)",
        "Bash(pip3 *)",
        "Bash(pnpm *)",
        "Bash(yarn *)",
        "Bash(python -m *)",
        "Bash(python3 *)",
        "Bash(uv --quiet *)",
        "Bash(*)",
        "Bash",
        "Bash(.venv/bin/*)",
    ],
)
def test_an_allow_rule_whose_wildcard_covers_a_runner_is_a_hit(rule: str) -> None:
    text = json.dumps({"permissions": {"allow": ["Read", rule]}}, indent=2)
    hits = scan_text(".claude/settings.json", text)
    assert [h.line for h in hits] == [5], rule
    assert rule in hits[0].why


@pytest.mark.parametrize(
    "rule",
    [
        "Bash(uv run --frozen *)",
        "Bash(uv run --locked pytest *)",
        "Bash(uv sync *)",
        "Bash(uv sync)",
        "Bash(uv lock *)",
        "Bash(bun test *)",
        "Bash(bun run *)",
        "Bash(git *)",
        "Bash(gh pr *)",
        "Bash(.venv/bin/gitleaks *)",
        "Bash(uv run --frozen python scripts/*)",
        "Bash(land *)",
        "Bash(mirror check *)",
    ],
)
def test_a_narrow_allow_rule_passes(rule: str) -> None:
    text = json.dumps({"permissions": {"allow": [rule]}}, indent=2)
    assert scan_text(".claude/settings.json", text) == [], rule


def test_a_dockerfile_written_by_a_shell_heredoc_is_read_as_a_dockerfile() -> None:
    text = "set -eu\ncat > Dockerfile <<'EOF'\nFROM python:3.12-slim\nRUN echo hi\nEOF\necho FROM python:3.12\n"
    assert [(h.line, h.why) for h in scan_text("build.sh", text)] == [
        (3, "image python:3.12-slim is not pinned by digest (@sha256:...)")
    ]
    piped = f"docker build -t x - <<EOF\nFROM {DIGEST}\nEOF\n"
    assert scan_text("build.sh", piped) == []
