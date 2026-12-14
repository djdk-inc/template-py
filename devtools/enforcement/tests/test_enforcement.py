"""The registry check on synthetic directive trees: red on every gap, green on a complete registry."""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

from enforcement import bullet_id, main, parse_bullets

REPO = Path(__file__).resolve().parents[2]

DIRECTIVE = textwrap.dedent(
    """\
    # 30. Example

    Intro prose is not a bullet.

    - Every push runs the gate,
      with a continuation line.
    - Nested parent:
      1. first numbered child
      2. second numbered child
    - A bullet with code:

      ```
      - not a bullet inside a fence
      ```

    | table | row |
    """
)


def bullets_of(root: Path) -> list[str]:
    return [b.id for b in parse_bullets(root / "directives" / "30-example.md")]


def write(root: Path, registry: str, directive: str = DIRECTIVE) -> None:
    (root / "directives").mkdir(parents=True, exist_ok=True)
    (root / "directives" / "30-example.md").write_text(directive)
    (root / "directives" / "enforcement.toml").write_text(textwrap.dedent(registry))


def judged(ids: list[str]) -> str:
    return "".join(f'[bullet.{i}]\nstatus = "judgment"\nreason = "taste"\n\n' for i in ids)


def run(root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(["--root", str(root), "--workspace", str(workspace)])
    return code, capsys.readouterr().out


@pytest.fixture
def root(tmp_path: Path) -> Path:
    write(tmp_path / "repo", "")
    return tmp_path / "repo"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "ws").mkdir()
    return tmp_path / "ws"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def sibling(workspace: Path, name: str, files: dict[str, str]) -> None:
    repo = workspace / name
    repo.mkdir()
    git(repo, "init", "-q")
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "seed")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_parses_items_at_any_depth_and_skips_fences(root: Path) -> None:
    bullets = parse_bullets(root / "directives" / "30-example.md")
    assert [b.line for b in bullets] == [5, 7, 8, 9, 10]
    assert bullets[0].text == "Every push runs the gate, with a continuation line."
    assert "not a bullet inside a fence" in bullets[4].text
    assert all(b.id.startswith("30-") for b in bullets)


def test_numbered_line_inside_a_paragraph_is_not_a_bullet(tmp_path: Path) -> None:
    path = tmp_path / "30-x.md"
    path.write_text("Filed as directive\n21. It extends directive 16.\n\n2. a real item\n\nText\n1. interrupts\n")
    assert [b.text for b in parse_bullets(path)] == ["a real item", "interrupts"]


def test_id_ignores_reflow_and_link_targets_but_not_words() -> None:
    assert bullet_id("30", "a b\n  c") == bullet_id("30", "a  b c")
    assert bullet_id("30", "see [x](a.md)") == bullet_id("30", "see [x](b.md)")
    assert bullet_id("30", "push runs the gate") != bullet_id("30", "push runs no gate")
    assert bullet_id("30", "Push runs the gate").startswith("30-push-runs-the-gate-")


def test_complete_registry_passes(root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(root, judged(bullets_of(root)))
    code, out = run(root, workspace, capsys)
    assert code == 0, out
    assert "coverage: 0 enforced (0 with a named gap) / 0 pending / 5 judgment / 0 unclassified of 5 bullets" in out
    assert out.splitlines()[-1] == "ENFORCEMENT: PASS"


def test_bullet_with_no_entry_fails(root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(root, judged(bullets_of(root)[1:]))
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert f"FAIL unregistered {bullets_of(root)[0]} (directives/30-example.md:5): Every push" in out
    assert "1 unclassified of 5" in out


def test_reworded_bullet_orphans_its_entry_and_names_the_rename(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = bullets_of(root)
    write(root, judged(old), DIRECTIVE.replace("runs the gate", "runs every gate"))
    new = bullets_of(root)
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert f"FAIL orphan entry {old[0]}: no such bullet in directive 30" in out
    assert f"FAIL reworded? rename entry {old[0]} -> {new[0]}" in out


def test_in_repo_enforcer_must_exist_and_hold_its_needle(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    (root / "gate.sh").write_text("pytest -n auto\n")
    registry = (
        f'[bullet.{ids[0]}]\nstatus = "enforced"\nby = ["development:gate.sh#-n auto"]\n\n'
        f'[bullet.{ids[1]}]\nstatus = "enforced"\nby = ["development:missing.sh"]\n\n'
        f'[bullet.{ids[2]}]\nstatus = "enforced"\nby = ["development:gate.sh#ruff"]\n\n' + judged(ids[3:])
    )
    write(root, registry)
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert f"FAIL enforcer missing {ids[1]}: development:missing.sh: no missing.sh in this repo" in out
    assert f"FAIL enforcer missing {ids[2]}: development:gate.sh#ruff: gate.sh does not contain 'ruff'" in out
    assert not [line for line in out.splitlines() if line.startswith("FAIL") and ids[0] in line]


def test_sibling_enforcer_checked_on_its_origin_main(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    sibling(workspace, "harness", {"rules/no-comments.yml": "id: no-comments\n"})
    registry = (
        f'[bullet.{ids[0]}]\nstatus = "enforced"\nby = ["harness:rules/no-comments.yml#no-comments"]\n\n'
        f'[bullet.{ids[1]}]\nstatus = "enforced"\nby = ["harness:rules/gone.yml"]\n\n' + judged(ids[2:])
    )
    write(root, registry)
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert f"FAIL enforcer missing {ids[1]}: harness:rules/gone.yml: no rules/gone.yml on harness origin/main" in out
    assert not [line for line in out.splitlines() if line.startswith("FAIL") and ids[0] in line]


def test_ruff_rule_ref_needs_the_quoted_code_on_origin_main(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    sibling(workspace, "harness", {"templates/pyproject.toml": 'select = ["E", "T20"]\n'})
    sibling(workspace, "template-py", {"pyproject.toml": 'select = ["E"]\nignore = ["T201"]\n'})
    registry = (
        f'[bullet.{ids[0]}]\nstatus = "enforced"\nby = [\'harness:templates/pyproject.toml#"T20"\']\n\n'
        f'[bullet.{ids[1]}]\nstatus = "enforced"\nby = [\'template-py:pyproject.toml#"T20"\']\n\n' + judged(ids[2:])
    )
    write(root, registry)
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert f'FAIL enforcer missing {ids[1]}: template-py:pyproject.toml#"T20": pyproject.toml does not contain' in out
    assert not [line for line in out.splitlines() if line.startswith("FAIL") and ids[0] in line]


def test_partial_enforcement_counts_its_gap(root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ids = bullets_of(root)
    (root / "gate.sh").write_text("gate\n")
    entry = f'[bullet.{ids[0]}]\nstatus = "enforced"\nby = ["development:gate.sh"]\ngap = "the docstring half"\n\n'
    write(root, entry + judged(ids[1:]))
    code, out = run(root, workspace, capsys)
    assert code == 0, out
    assert "coverage: 1 enforced (1 with a named gap) / 0 pending / 4 judgment" in out


def test_sibling_directory_and_repeated_files_resolve_in_one_batch(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    sibling(workspace, "harness", {"rules/a.yml": "id: a\n", "rules/b.yml": "id: b\n"})
    by = '["harness:rules", "harness:rules/a.yml#id: a", "harness:rules/b.yml#id: b"]'
    registry = "".join(f'[bullet.{i}]\nstatus = "enforced"\nby = {by}\n\n' for i in ids[:2]) + judged(ids[2:])
    write(root, registry)
    code, out = run(root, workspace, capsys)
    assert code == 0, out
    assert "2 enforced" in out


def test_sibling_with_no_checkout_is_unchecked_not_passed(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    write(root, f'[bullet.{ids[0]}]\nstatus = "enforced"\nby = ["harness:x.yml"]\n\n' + judged(ids[1:]))
    code, out = run(root, workspace, capsys)
    assert code == 0
    assert f"UNCHECKED {ids[0]}: harness:x.yml: no checkout at {workspace / 'harness'}" in out
    assert "1 enforcer pointers unchecked" in out


def test_pending_is_reported_and_counted_not_failed(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = bullets_of(root)
    write(root, f'[bullet.{ids[0]}]\nstatus = "pending"\nby = ["harness:not/yet.py"]\n\n' + judged(ids[1:]))
    code, out = run(root, workspace, capsys)
    assert code == 0
    assert f"PENDING {ids[0]}: harness:not/yet.py" in out
    assert "0 enforced (0 with a named gap) / 1 pending / 4 judgment" in out


def test_deferred_directive_counts_unclassified_without_failing(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(root, 'deferred = ["30"]\n')
    code, out = run(root, workspace, capsys)
    assert code == 0
    assert "DEFERRED directives 30: 5 bullets not classified yet" in out
    assert "5 unclassified of 5" in out


@pytest.mark.parametrize(
    ("entry", "error"),
    [
        ('status = "done"', "status must be one of enforced, pending, judgment"),
        ('status = "judgment"', "judgment needs a one-line reason"),
        ('status = "enforced"\nby = []', "enforced needs by ="),
        ('status = "enforced"\nby = ["no-colon"]', "enforced needs by ="),
        ('status = "judgment"\nreason = "r"\nnote = "x"', "unknown key 'note'"),
        ('status = "judgment"\nreason = "r"\ngap = "x"', "unknown key 'gap'"),
        ('status = "enforced"\nby = ["development:x"]\ngap = ""', "gap names the part still prose"),
    ],
)
def test_malformed_entry_fails(
    root: Path, workspace: Path, capsys: pytest.CaptureFixture[str], entry: str, error: str
) -> None:
    ids = bullets_of(root)
    write(root, f"[bullet.{ids[0]}]\n{entry}\n\n" + judged(ids[1:]))
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert error in out


def test_missing_or_broken_registry_fails(root: Path, workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / "directives" / "enforcement.toml").write_text("[bullet\n")
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert "coverage: unknown (registry does not parse)" in out
    (root / "directives" / "enforcement.toml").unlink()
    code, out = run(root, workspace, capsys)
    assert code == 1
    assert "FAIL no registry at directives/enforcement.toml" in out
