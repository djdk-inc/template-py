import subprocess
from pathlib import Path

from scripts.check import (
    Failure,
    Rule,
    backup_failures,
    config_failures,
    data_failures,
    devtools_failures,
    diff_failures,
    layout_failures,
    placeholder_failures,
    shim_failures,
)

ROOT = Path(__file__).resolve().parent.parent.parent


def test_this_tree_passes_every_rule() -> None:
    result = subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), "scripts/check.py"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_config_is_toml_in_one_home() -> None:
    assert config_failures(["pyproject.toml", "sgconfig.yml", "rules/x.yml", ".github/workflows/ci.yml"]) == []
    bad = ["setup.cfg", "ruff.toml", "app.ini", "config/app.yaml", "settings.xml"]
    assert [(f.rule, f.path) for f in config_failures(bad)] == [
        (Rule.SECOND_CONFIG_HOME, "setup.cfg"),
        (Rule.SECOND_CONFIG_HOME, "ruff.toml"),
        (Rule.CONFIG_IS_TOML, "app.ini"),
        (Rule.CONFIG_IS_TOML, "config/app.yaml"),
        (Rule.CONFIG_IS_TOML, "settings.xml"),
    ]


def test_data_is_pointed_to_never_bundled(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_bytes(b"x" * 11)
    (tmp_path / "uv.lock").write_bytes(b"x" * 11)
    (tmp_path / "small.py").write_bytes(b"x")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "rows.csv").write_bytes(b"x")
    paths = ["data/rows.jsonl", "tests/rows.csv", "big.txt", "uv.lock", "small.py"]
    assert [(f.rule, f.path) for f in data_failures(tmp_path, paths, 10)] == [
        (Rule.DATA_BUNDLED, "data/rows.jsonl"),
        (Rule.FILE_TOO_BIG, "big.txt"),
    ]


def test_backups_are_commits_never_copies() -> None:
    bad = ["a.py.bak", "a.orig", "notes~", "backups/a.py", "dist.zip", "a.bak.py"]
    assert backup_failures([*bad, "src/python/main.py", "backup.py"]) == [
        Failure(Rule.BACKUP_COPY, path) for path in bad
    ]


def test_src_holds_code_only_split_by_language() -> None:
    good = ["src/python/main.py", "src/python/pkg/py.typed", "scripts/gate.py"]
    bad = ["src/main.py", "src/python/data.json", "src/go/main.go", "scripts/x.ts"]
    assert [(f.rule, f.path) for f in layout_failures([*good, *bad])] == [
        (Rule.SRC_LAYOUT, "src/main.py"),
        (Rule.SRC_LAYOUT, "src/python/data.json"),
        (Rule.SRC_LAYOUT, "src/go/main.go"),
        (Rule.PYTHON_ONLY, "scripts/x.ts"),
    ]


def test_claude_md_is_a_one_line_import_of_agents_md(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n")
    assert shim_failures(tmp_path) == []
    (tmp_path / "CLAUDE.md").write_text("Read AGENTS.md\n")
    assert shim_failures(tmp_path) == [Failure(Rule.CLAUDE_SHIM, "CLAUDE.md")]
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n\nAlso: never push main.\n")
    assert shim_failures(tmp_path) == [Failure(Rule.CLAUDE_SHIM, "CLAUDE.md")]


def test_a_derived_project_replaces_every_placeholder(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# <Project name>\n`<Kept> in code` and <branch...>\n```\n<Fenced>\n```\n")
    assert placeholder_failures(tmp_path, ["README.md"], "template-py") == []
    assert placeholder_failures(tmp_path, ["README.md"], "real-app") == [
        Failure(Rule.PLACEHOLDER, "README.md", found="<Project name>")
    ]


def test_only_template_py_holds_devtools() -> None:
    paths = ["devtools/land/__init__.py", "README.md"]
    assert devtools_failures(paths, "template-py") == []
    assert devtools_failures(paths, "medbot") == [Failure(Rule.DEVTOOLS_COPIED, "devtools/")]
    assert devtools_failures(["README.md"], "medbot") == []


def repo(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.1.0"\n')
    for path in ("src/python/main.py", "scripts/old.py", "PRODUCT.md", "HISTORY.md"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("x\n")
    commit(tmp_path, "base")
    subprocess.run(["git", "branch", "base"], cwd=tmp_path, check=True)
    return tmp_path


def commit(path: Path, message: str) -> None:
    if not (path / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "work/x"], cwd=path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, "commit", "-qm", message], cwd=path, check=True)


def test_src_changes_carry_product_or_history(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / "src/python/main.py").write_text("y\n")
    assert diff_failures(root, "base...HEAD") == [Failure(Rule.SRC_WITHOUT_REASON, "base...HEAD")]
    (root / "PRODUCT.md").write_text("y\n")
    assert diff_failures(root, "base...HEAD") == []


def test_new_scripts_and_rules_carry_a_history_section(tmp_path: Path) -> None:
    root = repo(tmp_path)
    (root / "rules").mkdir()
    (root / "rules/new.yml").write_text("id: x\n")
    (root / "scripts/old.py").write_text("changed\n")
    commit(root, "new rule")
    assert diff_failures(root, "base...HEAD") == [Failure(Rule.NEW_FILE_WITHOUT_HISTORY, "rules/new.yml")]
    (root / "HISTORY.md").write_text("y\n")
    assert diff_failures(root, "base...HEAD") == []


def test_an_unreadable_base_fails_closed(tmp_path: Path) -> None:
    root = repo(tmp_path)
    assert [f.rule for f in diff_failures(root, f"{'b' * 40}...HEAD")] == [Rule.DIFF_UNREADABLE]
