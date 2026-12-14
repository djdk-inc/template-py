"""FR-12: a PRODUCT.md FR missing any part of the FR contract, or naming an eval file that does not exist, fails."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from frlint import Place, lint, main, parse

GOOD = """# App

## User workflows

### W1: Import

```mermaid
flowchart LR
  csv[(bank CSV)] -->|rows| import[Import rows · FR-1] --> ledger[(ledger)]
```

## Owner inputs

1. **Bank export** dropped in the data home: waiting.

## Feature requests

```md
### FR-<NNN>: example
- **Status:** open
```

### FR-1: Rows import

- **Outcome:** When he drops a CSV, he ends up with every row in the ledger.
- **Workflow:** W1: Import rows
- **Substrate:** cloud, owner (his bank export)
- **Owner inputs:** 1
- **Acceptance:**
  - every row lands
- **Status:** done
- **PR:** https://github.com/djdk-inc/app/pull/1
- **Eval:** `tests/test_fr1.py` over recorded rows
- **Live eval:** `evals/live_fr1.py` (read-only: reads the real ledger)
"""


def repo(tmp_path: Path, product: str, pyproject: str = "") -> Path:
    root = tmp_path / "app"
    (root / "tests").mkdir(parents=True)
    (root / "evals").mkdir()
    (root / "tests" / "test_fr1.py").write_text("", encoding="utf-8")
    (root / "evals" / "live_fr1.py").write_text("", encoding="utf-8")
    (root / "PRODUCT.md").write_text(product, encoding="utf-8")
    if pyproject:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def keys(tmp_path: Path, product: str) -> set[str]:
    root = repo(tmp_path, product)
    gaps, _ = lint(parse(product), Place(root, "app", tmp_path))
    return {gap.key for gap in gaps}


def test_a_complete_fr_passes(tmp_path: Path) -> None:
    root = repo(tmp_path, GOOD)
    assert main([str(root / "PRODUCT.md")]) == 0


def test_the_example_inside_a_fence_is_not_an_fr() -> None:
    assert [fr.number for fr in parse(GOOD).frs] == [1]


@pytest.mark.parametrize("field", ["Outcome", "Workflow", "Substrate", "Owner inputs", "Status", "PR", "Live eval"])
def test_each_missing_field_is_a_gap(tmp_path: Path, field: str) -> None:
    product = "\n".join(line for line in GOOD.splitlines() if not line.startswith(f"- **{field}:**"))
    assert f"FR1 {field.lower().replace(' ', '-')}" in keys(tmp_path, product)


def test_missing_acceptance_is_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace("- **Acceptance:**\n  - every row lands\n", "")
    assert "FR1 acceptance" in keys(tmp_path, product)


def test_a_workflow_with_no_heading_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 workflow" in keys(tmp_path, GOOD.replace("W1: Import rows", "W2: Import rows"))


def test_an_unknown_substrate_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 substrate" in keys(tmp_path, GOOD.replace("cloud, owner (his bank export)", "laptop"))


def test_a_mac_substrate_without_its_reason_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 substrate" in keys(tmp_path, GOOD.replace("cloud, owner (his bank export)", "cloud, mac, owner (x)"))


def test_an_owner_substrate_with_no_owner_input_is_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace("- **Owner inputs:** 1", "- **Owner inputs:** none")
    assert {"FR1 owner-inputs", "owner1 needed"} <= keys(tmp_path, product)


def test_an_owner_input_not_listed_in_the_section_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 owner-inputs" in keys(tmp_path, GOOD.replace("- **Owner inputs:** 1", "- **Owner inputs:** 1, 2"))


def test_an_owner_item_with_no_status_is_a_gap(tmp_path: Path) -> None:
    assert "owner1 status" in keys(tmp_path, GOOD.replace(": waiting.", "."))


def test_a_file_with_frs_and_no_owner_inputs_section_is_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace("## Owner inputs", "## Inputs").replace("- **Owner inputs:** 1", "- **Owner inputs:** none")
    product = product.replace("cloud, owner (his bank export)", "cloud")
    assert keys(tmp_path, product) == {"doc owner-inputs"}


def test_an_unknown_status_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 status" in keys(tmp_path, GOOD.replace("- **Status:** done", "- **Status:** shipped"))


def test_done_without_a_pr_url_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 pr" in keys(tmp_path, GOOD.replace("https://github.com/djdk-inc/app/pull/1", "none yet"))


def test_done_with_no_live_eval_is_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace("`evals/live_fr1.py` (read-only: reads the real ledger)", "none yet")
    assert "FR1 live-eval" in keys(tmp_path, product)


def test_open_with_none_yet_evals_passes(tmp_path: Path) -> None:
    product = GOOD.replace("- **Status:** done", "- **Status:** open (not built)")
    product = product.replace("`tests/test_fr1.py` over recorded rows", "none yet")
    assert (
        keys(tmp_path, product.replace("`evals/live_fr1.py` (read-only: reads the real ledger)", "none yet")) == set()
    )


def test_an_eval_path_that_does_not_exist_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 eval-path" in keys(tmp_path, GOOD.replace("tests/test_fr1.py", "tests/test_fr9.py"))


def test_an_eval_that_names_no_file_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 eval" in keys(tmp_path, GOOD.replace("`tests/test_fr1.py` over recorded rows", "the unit tests"))


def test_a_bare_eval_file_name_is_found_anywhere_in_the_repo(tmp_path: Path) -> None:
    assert keys(tmp_path, GOOD.replace("`tests/test_fr1.py`", "`test_fr1.py`")) == set()


def test_a_github_link_to_a_missing_file_is_a_gap(tmp_path: Path) -> None:
    link = "[`t`](https://github.com/djdk-inc/app/blob/main/tests/gone.py)"
    assert "FR1 eval-path" in keys(tmp_path, GOOD.replace("`tests/test_fr1.py`", link))


def test_a_live_eval_that_does_not_say_read_only_or_writes_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 live-eval" in keys(tmp_path, GOOD.replace("(read-only: reads the real ledger)", "(the ledger)"))


def test_another_repos_path_is_checked_in_its_sibling_checkout(tmp_path: Path) -> None:
    (tmp_path / "development" / "preflight").mkdir(parents=True)
    product = GOOD.replace("`tests/test_fr1.py`", "djdk-inc/development `preflight/missing.py`")
    assert "FR1 eval-path" in keys(tmp_path, product)


def test_another_repos_path_without_a_checkout_is_a_note_not_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace("`tests/test_fr1.py`", "djdk-inc/elsewhere `x/y.py`")
    root = repo(tmp_path, product)
    gaps, notes = lint(parse(product), Place(root, "app", tmp_path))
    assert (gaps, len(notes)) == ([], 1)


def test_a_dropped_fr_needs_no_other_field(tmp_path: Path) -> None:
    assert (
        keys(tmp_path, GOOD + "\n### FR-2: Old\n\n- **Status:** dropped (David, 2026-12-05, folded into FR-1)\n")
        == set()
    )


def test_a_reused_fr_number_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 heading" in keys(tmp_path, GOOD + GOOD[GOOD.index("### FR-1") :])


def test_a_known_gap_passes_and_a_new_one_fails(tmp_path: Path) -> None:
    product = "\n".join(line for line in GOOD.splitlines() if not line.startswith("- **Substrate:**"))
    root = repo(tmp_path, product, '[tool.frlint]\nknown = ["FR1 substrate"]\n')
    assert (main([str(root / "PRODUCT.md")]), main(["--all", str(root / "PRODUCT.md")])) == (0, 1)


def test_a_known_entry_that_is_fixed_fails_until_removed(tmp_path: Path) -> None:
    root = repo(tmp_path, GOOD, '[tool.frlint]\nknown = ["FR1 substrate"]\n')
    assert main([str(root / "PRODUCT.md")]) == 1


def test_a_missing_file_fails(tmp_path: Path) -> None:
    assert main([str(tmp_path / "PRODUCT.md")]) == 1


def test_an_open_fr_past_three_clean_room_rounds_is_a_gap(tmp_path: Path) -> None:
    product = GOOD.replace(
        "- **Status:** done", "- **Status:** open (clean room: 4 rounds, the slot check still fails)"
    )
    assert "FR1 clean-room" in keys(tmp_path, product)


def test_an_open_fr_at_three_clean_room_rounds_passes(tmp_path: Path) -> None:
    product = GOOD.replace("- **Status:** done", "- **Status:** open (clean room: 3 rounds, flagged: slot check fails)")
    assert keys(tmp_path, product) == set()


def test_a_scratch_worktree_checks_siblings_beside_the_main_checkout(tmp_path: Path) -> None:
    product = GOOD.replace("`tests/test_fr1.py`", "djdk-inc/sibling `x/gone.py`")
    root = repo(tmp_path, product)
    (tmp_path / "sibling" / "x").mkdir(parents=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "-C", str(root), *ident, "commit", "-qm", "x"], check=True)
    scratch = root / ".git" / "land" / "tree"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", str(scratch)], check=True)
    assert main([str(scratch / "PRODUCT.md")]) == 1


def test_a_known_gap_left_unchecked_without_its_checkout_is_not_stale(tmp_path: Path) -> None:
    product = GOOD.replace("`tests/test_fr1.py`", "djdk-inc/elsewhere `x/y.py`")
    root = repo(tmp_path, product, '[tool.frlint]\nknown = ["FR1 eval-path"]\n')
    assert main([str(root / "PRODUCT.md")]) == 0


def test_a_bare_eval_path_that_exists_counts(tmp_path: Path) -> None:
    product = GOOD.replace("`tests/test_fr1.py` over", "tests/test_fr1.py over")
    assert keys(tmp_path, product) == set()


def test_a_bare_eval_path_that_does_not_exist_fails(tmp_path: Path) -> None:
    product = GOOD.replace("`tests/test_fr1.py` over", "tests/test_missing.py over")
    assert "FR1 eval-path" in keys(tmp_path, product)


def test_an_unnumbered_fr_is_still_checked(tmp_path: Path) -> None:
    product = GOOD.replace("### FR-1: Rows", "### FR-NNN: Rows").replace("· FR-1]", "· FR-NNN]")
    product = product.replace("- **Owner inputs:** 1\n", "")
    assert keys(tmp_path, product) == {"FR-NNN@23 owner-inputs", "owner1 needed"}


def test_an_fr_missing_from_its_workflow_diagram_fails(tmp_path: Path) -> None:
    product = GOOD.replace("· FR-1]", "]")
    assert keys(tmp_path, product) == {"FR1 workflow-node"}


def test_a_bullet_workflow_counts_its_own_lines(tmp_path: Path) -> None:
    product = GOOD.replace("### W1: Import\n", "- **W1 Import:** drop a CSV, FR-1 imports it\n").replace("· FR-1]", "]")
    assert keys(tmp_path, product) == set()


def test_a_step_still_tagged_fr_nnn_after_land_numbers_the_heading_is_a_note(tmp_path: Path) -> None:
    product = GOOD.replace("· FR-1]", "· FR-NNN]")
    root = repo(tmp_path, product)
    gaps, notes = lint(parse(product), Place(root, "app", tmp_path))
    assert gaps == []
    assert any("FR-NNN" in note for note in notes)


def test_a_scratch_output_under_work_is_not_an_eval_file(tmp_path: Path) -> None:
    product = GOOD.replace(
        "(read-only: reads the real ledger)", "(read-only: reads the real ledger, report in `work/live.json`)"
    )
    root = repo(tmp_path, product)
    (root / "work").mkdir()
    gaps, _ = lint(parse(product), Place(root, "app", tmp_path))
    assert gaps == []


def test_owner_input_numbers_may_carry_notes_in_brackets(tmp_path: Path) -> None:
    product = GOOD.replace(
        "1. **Bank export** dropped in the data home: waiting.",
        "1. **Bank export**: waiting.\n2. **Match rule**: waiting.",
    )
    product = product.replace("- **Owner inputs:** 1\n", "- **Owner inputs:** 1 (the live eval), 2 (a decision)\n")
    assert keys(tmp_path, product) == set()


def test_a_repo_without_pyproject_keeps_known_gaps_in_package_json(tmp_path: Path) -> None:
    product = GOOD.replace("- **Live eval:** `evals/live_fr1.py` (read-only: reads the real ledger)\n", "")
    root = repo(tmp_path, product)
    (root / "package.json").write_text('{"name": "app", "frlint": {"known": ["FR1 live-eval"]}}', encoding="utf-8")
    assert main([str(root / "PRODUCT.md")]) == 0


WORKSHOP = """# App

## User workflows

### W1: Import

```mermaid
flowchart LR
  csv[(bank CSV)] -->|rows| import[Import rows · FR-1] --> ledger[(ledger)]
```

## Owner inputs

1. **Bank export** dropped in the data home: waiting.

## Feature requests

### FR-1: Rows import

**Outcome:** When he drops a CSV, he gets every row in the ledger.
**Status:** workshopped · **PR:** none yet · **Eval:** `tests/test_fr1.py` · **Live eval:** `evals/live_fr1.py` (read-only)

**Workflow** (W1): the user's steps, start to end.
1. He drops the CSV.
- Your touch points: the bank export, once a month

**Nouns and verbs**
- CSV: the bank's export, in the data home.
- Edge cases: an empty CSV → nothing lands.

**How it works** (3 to 5 sentences, plain words)

The importer reads each row and writes it to the ledger.

**System and data flow:**

```mermaid
flowchart LR
  csv[(CSV)] -->|rows| ledger[(ledger)]
```

**Acceptance** (each one checkable)
1. every row lands

**Eval** (Inspect AI)
- Dataset: recorded exports
- Solver: `nothing/here.py` runs the importer
- Scorer: rows in the ledger

**Dependencies:** bank export: you, once (owner input 1); ledger: ready

**Scope:** the importer and its ledger writes.
"""


def test_a_workshopped_fr_in_the_template_passes(tmp_path: Path) -> None:
    root = repo(tmp_path, WORKSHOP)
    assert main([str(root / "PRODUCT.md")]) == 0


def test_the_status_line_carries_four_fields() -> None:
    fields = parse(WORKSHOP).frs[0].fields
    assert (fields["status"], fields["pr"], fields["eval"]) == ("workshopped", "none yet", "`tests/test_fr1.py`")
    assert fields["live eval"] == "`evals/live_fr1.py` (read-only)"


def test_the_eval_block_is_the_plan_not_the_eval_path() -> None:
    fields = parse(WORKSHOP).frs[0].fields
    assert fields["eval"] == "`tests/test_fr1.py`" and "Dataset" in fields["eval plan"]


def test_a_block_field_takes_the_lines_under_it() -> None:
    assert "every row lands" in parse(WORKSHOP).frs[0].fields["acceptance"]


@pytest.mark.parametrize("label", ["**Dependencies:**", "**Scope:**"])
def test_the_template_needs_no_substrate_or_owner_inputs_line(tmp_path: Path, label: str) -> None:
    product = (
        WORKSHOP if label == "**Scope:**" else WORKSHOP.replace("**Scope:** the importer and its ledger writes.\n", "")
    )
    found = keys(tmp_path, product)
    assert not {"FR1 substrate", "FR1 owner-inputs", "owner1 needed"} & found


@pytest.mark.parametrize(
    "label", ["**Outcome:**", "**Acceptance**", "**Dependencies:**", "**Nouns and verbs**", "**How it works**"]
)
def test_each_missing_template_field_is_a_gap(tmp_path: Path, label: str) -> None:
    product = "\n".join(line for line in WORKSHOP.splitlines() if not line.startswith(label))
    name = label.strip("*:").lower().replace(" ", "-")
    assert f"FR1 {name}" in keys(tmp_path, product)


def test_an_open_template_fr_needs_no_design_yet(tmp_path: Path) -> None:
    product = WORKSHOP.replace("**Status:** workshopped", "**Status:** open").replace("**How it works**", "**Later**")
    assert not {k for k in keys(tmp_path, product) if k.startswith("FR1")}


def test_a_workshopped_fr_without_its_eval_is_a_gap(tmp_path: Path) -> None:
    product = WORKSHOP.replace("**Eval:** `tests/test_fr1.py`", "**Eval:** none yet")
    assert "FR1 eval" in keys(tmp_path, product)


def test_building_is_a_status(tmp_path: Path) -> None:
    assert "FR1 status" not in keys(tmp_path, WORKSHOP.replace("workshopped ·", "building ·"))


def test_a_dependency_with_no_mark_is_a_gap(tmp_path: Path) -> None:
    product = WORKSHOP.replace("bank export: you, once (owner input 1); ledger: ready", "bank export, ledger")
    assert {"FR1 dependencies", "owner1 needed"} <= keys(tmp_path, product)


def test_a_dependency_naming_an_unlisted_owner_input_is_a_gap(tmp_path: Path) -> None:
    assert "FR1 dependencies" in keys(tmp_path, WORKSHOP.replace("owner input 1", "owner input 2"))


def test_a_template_only_file_needs_no_owner_inputs_section(tmp_path: Path) -> None:
    product = WORKSHOP.replace("## Owner inputs\n\n1. **Bank export** dropped in the data home: waiting.\n", "")
    product = product.replace(" (owner input 1)", "")
    assert "doc owner-inputs" not in keys(tmp_path, product)


def test_a_diagram_under_a_block_field_is_its_body() -> None:
    assert "flowchart" in parse(WORKSHOP).frs[0].fields["system and data flow"]
