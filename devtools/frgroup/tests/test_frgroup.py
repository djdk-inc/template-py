"""Directive 44: a branch that builds more than one FR group fails; one group, docs only, or exempt passes."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from frgroup import Refused, check, ids, main, path_ids

PRODUCT = """# App

## Feature requests

### FR-1: Import

- **Group:** {g1}
- **Status:** open
- **Touches:** `src/a/**`

### FR-2: Export

- **Group:** {g2}
- **Status:** open
- **Touches:** `src/b/**`

### FR-3: Report

- **Status:** open
"""


def sh(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


class Repo:
    def __init__(self, root: Path, g1: str = "io", g2: str = "io", pyproject: str = "") -> None:
        self.root = root
        root.mkdir()
        sh(root, "init", "-q", "-b", "main")
        sh(root, "config", "user.email", "t@example.com")
        sh(root, "config", "user.name", "t")
        self.write({"PRODUCT.md": PRODUCT.format(g1=g1, g2=g2), "src/a/x.py": "", "src/b/y.py": ""})
        if pyproject:
            self.write({"pyproject.toml": pyproject})
        self.commit("seed")

    def write(self, files: dict[str, str]) -> None:
        for name, body in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")

    def commit(self, message: str, files: dict[str, str] | None = None) -> None:
        if files:
            self.write(files)
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-qm", message)

    def branch(self, name: str, start: str = "main") -> None:
        sh(self.root, "switch", "-q", "-c", name, start)

    def product(self) -> str:
        return (self.root / "PRODUCT.md").read_text(encoding="utf-8")


def red(repo: Repo) -> list[str]:
    verdict = check(repo.root)
    assert not verdict.ok, verdict.lines
    return verdict.lines


def green(repo: Repo) -> list[str]:
    verdict = check(repo.root)
    assert verdict.ok, verdict.lines
    return verdict.lines


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("FR7: x", {7}),
        ("FR-007 fix", {7}),
        ("fr_7 x", {7}),
        ("FR13-17: stack", {13, 14, 15, 16, 17}),
        ("FR13 to FR17", {13, 14, 15, 16, 17}),
        ("FR13..FR17", {13, 14, 15, 16, 17}),
        ("FR8/9 thing", {8, 9}),
        ("FR8 & FR9", {8, 9}),
        ("FR8, 9 and 10: a", {8, 9, 10}),
        ("FR7, 3 fixes", {7}),
        ("FR-070-071", {70, 71}),
        ("free 2 frames", set[int]()),
    ],
)
def test_subjects_name_frs_in_every_spelling(text: str, expected: set[int]) -> None:
    assert ids(text) == expected


def test_paths_name_frs() -> None:
    assert path_ids("tests/check_fr065.py") == {65}
    assert path_ids("evals/fr7/case.toml") == {7}
    assert path_ids("src/frame.py") == set()


def test_two_singleton_frs_named_in_commits_fail_and_name_both(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("FR1: import", {"src/a/x.py": "1"})
    repo.commit("FR3: report", {"src/c.py": "3"})
    lines = red(repo)
    assert any(line.startswith("  group io: FR1") for line in lines)
    assert any(line.startswith("  group fr3: FR3") for line in lines)


def test_two_frs_in_one_declared_group_pass(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/io")
    repo.commit("FR1 and FR2: import and export", {"src/a/x.py": "1", "src/b/y.py": "2"})
    assert green(repo)[0] == "work/io: one FR group"


def test_a_range_in_one_subject_counts_every_fr(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("FR1-3: everything", {"src/c.py": "x"})
    red(repo)


def test_groups_come_from_main_so_a_branch_cannot_merge_them(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("FR1, FR2", {"PRODUCT.md": repo.product().replace("**Group:** b", "**Group:** a"), "src/c.py": "x"})
    lines = red(repo)
    assert any(line.startswith("FR2 moves from group b to a") for line in lines)


def test_giving_an_ungrouped_fr_a_group_on_a_branch_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    product = repo.product().replace("### FR-3: Report\n", "### FR-3: Report\n\n- **Group:** io\n")
    repo.commit("FR1 and FR3", {"PRODUCT.md": product, "src/c.py": "x"})
    assert any(line.startswith("FR3 moves from group fr3 to io") for line in red(repo))


def test_a_path_naming_another_group_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("FR1: import", {"src/a/x.py": "1", "tests/check_fr3.py": ""})
    assert any("path tests/check_fr3.py" in line for line in red(repo))


def test_editing_another_frs_section_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    product = repo.product().replace("### FR-3: Report\n", "### FR-3: Report\n\n- **Outcome:** a report\n")
    repo.commit("FR1: import", {"PRODUCT.md": product, "src/a/x.py": "1"})
    assert any(line.startswith("  group fr3: FR3 (PRODUCT.md)") for line in red(repo))


def test_a_depends_line_in_a_section_counts_only_for_that_section(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    product = repo.product().replace("- **Group:** b\n", "- **Group:** b\n- **Depends:** FR-1\n")
    repo.commit("FR2: export", {"PRODUCT.md": product, "src/b/y.py": "2"})
    green(repo)


def test_touches_globs_of_two_groups_fail_with_no_fr_named(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("tidy", {"src/a/x.py": "1", "src/b/y.py": "2"})
    lines = red(repo)
    assert any("Touches src/a/x.py" in line for line in lines)
    assert any("Touches src/b/y.py" in line for line in lines)


def test_a_done_frs_touches_do_not_count(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    sh(repo.root, "switch", "-q", "main")
    repo.commit(
        "FR2 done",
        {
            "PRODUCT.md": repo.product().replace(
                "- **Group:** b\n- **Status:** open", "- **Group:** b\n- **Status:** done"
            )
        },
    )
    repo.branch("work/x")
    repo.commit("tidy", {"src/a/x.py": "1", "src/b/y.py": "2"})
    green(repo)


def test_a_stack_on_another_groups_branch_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/a")
    repo.commit("FR1: import", {"src/a/x.py": "1"})
    repo.branch("work/b", "work/a")
    repo.commit("FR2: export", {"src/b/y.py": "2"})
    red(repo)


def test_docs_only_passes_however_many_frs_it_names(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/docs")
    repo.commit("FR1-3: write up", {"PRODUCT.md": repo.product() + "\n### FR-4: More\n"})
    assert green(repo)[0] == "work/docs: docs only (writing FRs is not building them)"


def test_a_doc_like_name_elsewhere_is_code(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("FR1 and FR2", {"skills/s/SKILL.md": "x"})
    red(repo)


def test_an_exempt_branch_on_main_passes_but_exempting_itself_does_not(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b", pyproject='[tool.frgroup]\nexempt = ["work/old"]\n')
    repo.branch("work/old")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    assert green(repo)[0].startswith("skipped: work/old is exempt")
    repo.branch("work/new", "main")
    repo.commit("FR1 and FR2", {"src/c.py": "x", "pyproject.toml": '[tool.frgroup]\nexempt = ["work/new"]\n'})
    red(repo)


def test_code_naming_no_fr_group_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("tidy", {"src/c.py": "x"})
    assert "names no FR group" in red(repo)[0]


def test_a_group_trailer_declares_the_group(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("tidy\n\nFR-group: a", {"src/c.py": "x"})
    assert green(repo)[0] == "work/x: one FR group"
    repo.commit("more\n\nFR-group: b", {"src/d.py": "x"})
    red(repo)


def test_a_group_line_counts_anywhere_in_the_message(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("tidy\n\nFR-group: a\n\nCo-Authored-By: someone <s@example.com>", {"src/c.py": "x"})
    assert green(repo)[0] == "work/x: one FR group"


def test_a_group_trailer_naming_no_group_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("tidy\n\nFR-group: nosuch", {"src/c.py": "x"})
    assert any("names no group" in line for line in red(repo))


def test_work_outside_every_group_says_why(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("tidy\n\nFR-group: none (lint fixes)", {"src/c.py": "x"})
    assert green(repo)[0].startswith("work/x: outside every FR group")


def test_dependency_files_alone_pass(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/deps")
    repo.commit("bump", {"uv.lock": "x", "pyproject.toml": "[project]\n"})
    assert green(repo)[0] == "work/deps: dependency and tooling files only"


def test_a_docs_only_regroup_needs_a_regroup_trailer(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/docs")
    repo.commit("merge groups", {"PRODUCT.md": repo.product().replace("**Group:** b", "**Group:** a")})
    assert any("Regroup" in line for line in red(repo))
    repo.commit("say why\n\nRegroup: one export path", {"README.md": "x"})
    green(repo)


def test_a_merge_commits_subject_counts(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/side")
    repo.commit("tidy\n\nFR-group: none (scratch)", {"src/c.py": "x"})
    repo.branch("work/x", "main")
    repo.commit("FR1: import", {"src/a/x.py": "1"})
    sh(repo.root, "merge", "-q", "--no-ff", "-m", "FR2: bring in export", "work/side")
    red(repo)


def test_an_unclosed_fence_in_product_fails(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("FR1: import", {"PRODUCT.md": repo.product() + "\n```\n### FR-9: hidden\n", "src/a/x.py": "1"})
    assert "unclosed code fence" in red(repo)[0]


def test_a_bad_exempt_list_is_refused(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", pyproject='[tool.frgroup]\nexempt = "work/x"\n')
    repo.branch("work/x")
    repo.commit("FR1: import", {"src/a/x.py": "1"})
    with pytest.raises(Refused):
        check(repo.root)


def test_origin_head_is_not_trusted_for_main(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    sh(repo.root, "update-ref", "refs/remotes/origin/main", "main")
    sh(repo.root, "update-ref", "refs/remotes/origin/work/x", "work/x")
    sh(repo.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/work/x")
    red(repo)


def test_stdin_checks_each_pushed_branch_by_its_remote_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b", pyproject='[tool.frgroup]\nexempt = ["work/old"]\n')
    repo.branch("work/two")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    two = sh(repo.root, "rev-parse", "HEAD")
    sh(repo.root, "switch", "-q", "main")
    zero = "0" * 40
    cases = [
        (f"refs/heads/local {two} refs/heads/work/two {zero}\n", 0),
        (f"refs/heads/local {two} refs/heads/work/old {zero}\n", 0),
        (f"refs/heads/work/old {two} refs/heads/work/new {zero}\n", 0),
        (f"refs/heads/main {two} refs/heads/main {zero}\n", 0),
        (f"(delete) {zero} refs/heads/work/two {two}\n", 0),
    ]
    for line, code in cases:
        monkeypatch.setattr("sys.stdin", io.StringIO(line))
        assert main(["--root", str(repo.root), "--stdin"]) == code, (line, capsys.readouterr().out)


def test_stdin_in_lands_scratch_tree_still_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b", pyproject="[tool.frgroup]\n")
    repo.branch("work/x")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    sha = sh(repo.root, "rev-parse", "HEAD")
    tree = repo.root / ".git" / "land" / "tree"
    sh(repo.root, "worktree", "add", "-q", "--detach", str(tree), "work/x")
    monkeypatch.setattr("sys.stdin", io.StringIO(f"HEAD {sha} refs/heads/work/x {'0' * 40}\n"))
    assert main(["--root", str(tree), "--stdin"]) == 0


def test_an_fr_number_not_in_product_is_a_note(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    repo.commit("FR1 after FR99", {"src/a/x.py": "1"})
    assert any(line.startswith("note: FR99") for line in green(repo))


def test_no_main_fails_closed(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()
    sh(root, "init", "-q", "-b", "trunk")
    sh(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "seed")
    with pytest.raises(Refused):
        check(root)
    assert main(["--root", str(root)]) == 1


def test_the_cli_names_two_groups_and_stays_green(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b")
    repo.branch("work/x")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    assert main(["--root", str(repo.root)]) == 0
    out = capsys.readouterr().out
    assert "split: one branch per group" in out and "scope is soft" in out


def test_lands_scratch_tree_is_skipped_unless_land_asks(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r", g1="a", g2="b", pyproject="[tool.frgroup]\n")
    repo.branch("work/x")
    repo.commit("FR1 and FR2", {"src/c.py": "x"})
    tree = repo.root / ".git" / "land" / "tree"
    sh(repo.root, "worktree", "add", "-q", "--detach", str(tree), "work/x")
    assert check(tree).ok
    assert not check(tree, require_config=True).ok


def test_a_blank_line_added_at_an_frs_end_does_not_touch_it(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "r")
    repo.branch("work/x")
    product = repo.product().replace("`src/a/**`\n", "`src/a/**`\n\n\n")
    repo.commit("FR3: report", {"PRODUCT.md": product, "src/c.py": "x"})
    green(repo)
