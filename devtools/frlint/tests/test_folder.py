"""PRODUCT/ folders: each FR page carries every template field, a known status, FR_<n>_ file names and its eval;
frlint writes the index, IN PROGRESS then OPEN then RESOLVED."""

from __future__ import annotations

import subprocess
from pathlib import Path

from frlint import main
from frlint.folder import FIELDS

FILLED = {name: f"named thing for {name}" for name in FIELDS}


def page(number: int, status: str, title: str, values: dict[str, str] | None = None, pr: str = "none yet") -> str:
    fields = {**FILLED, "status": status, "outcome": f"Outcome of FR{number}.", "pr": pr, **(values or {})}
    body = "\n".join(f'<p data-field="{name}">{value}</p>' for name, value in fields.items())
    return f"<!DOCTYPE html><html><head><title>t</title><meta charset='utf-8'></head><body><h1>FR{number}: {title}</h1>\n{body}</body></html>"


def product(tmp_path: Path, pages: dict[int, str], evals: tuple[int, ...] = ()) -> Path:
    root = tmp_path / "app"
    folder = root / "PRODUCT"
    folder.mkdir(parents=True)
    (folder / "PROJECT.md").write_text("# App\n", encoding="utf-8")
    for number, html in pages.items():
        (folder / f"FR-{number}").mkdir()
        (folder / f"FR-{number}" / f"FR_{number}_FEATURE.html").write_text(html, encoding="utf-8")
    for number in evals:
        (folder / f"FR-{number}" / f"FR_{number}_EVAL.py").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return folder


PR = '<a href="https://github.com/djdk-inc/app/pull/7">#7</a>'


def run(folder: Path, capsys: object, *extra: str) -> tuple[int, str]:
    code = main([str(folder), *extra])
    return code, capsys.readouterr().out  # type: ignore[attr-defined]


def test_complete_folder_passes_and_writes_the_index_in_status_order(tmp_path: Path, capsys: object) -> None:
    folder = product(
        tmp_path,
        {
            7: page(7, "RESOLVED", "Make Apples Green", pr=PR),
            8: page(8, "OPEN", "Sort Pears"),
            9: page(9, "IN PROGRESS", "Count Plums"),
        },
        evals=(7, 9),
    )
    code, out = run(folder, capsys)
    assert code == 0, out
    index = (folder / "README.md").read_text(encoding="utf-8")
    assert index.index("FR-9") < index.index("FR-8") < index.index("FR-7")
    assert "Make Apples Green" in index and "Status: RESOLVED · PR: https://github.com/djdk-inc/app/pull/7" in index
    assert "Outcome of FR8." in index
    assert run(folder, capsys, "--check")[0] == 0


def test_check_fails_on_a_stale_index_and_writes_nothing(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {8: page(8, "OPEN", "Sort Pears")})
    code, out = run(folder, capsys, "--check")
    assert code == 1 and "doc index" in out and not (folder / "README.md").exists()


def test_an_unknown_status_is_a_gap(tmp_path: Path, capsys: object) -> None:
    assert "FR8 status" in run(product(tmp_path, {8: page(8, "done", "x")}), capsys)[1]


def test_a_missing_field_is_a_gap(tmp_path: Path, capsys: object) -> None:
    html = page(8, "OPEN", "x").replace('<p data-field="scope">named thing for scope</p>', "")
    assert "FR8 scope: missing" in run(product(tmp_path, {8: html}), capsys)[1]


def test_open_needs_only_core_fields_filled(tmp_path: Path, capsys: object) -> None:
    code, out = run(product(tmp_path, {8: page(8, "OPEN", "x", {"how": "{Claude's words}"})}), capsys)
    assert code == 0, out
    code, out = run(product(tmp_path / "b", {8: page(8, "OPEN", "x", {"outcome": "{One crisp sentence}"})}), capsys)
    assert "FR8 outcome" in out


def test_in_progress_needs_every_field_and_the_eval(tmp_path: Path, capsys: object) -> None:
    out = run(product(tmp_path, {9: page(9, "IN PROGRESS", "x", {"risks": ""})}), capsys)[1]
    assert "FR9 risks" in out and "FR9 eval-file" in out


def test_resolved_needs_a_pr_url(tmp_path: Path, capsys: object) -> None:
    assert "FR7 pr" in run(product(tmp_path, {7: page(7, "RESOLVED", "x")}, evals=(7,)), capsys)[1]


def test_a_file_without_the_prefix_is_a_gap(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {8: page(8, "OPEN", "x")})
    (folder / "FR-8" / "notes.md").write_text("", encoding="utf-8")
    assert "FR8 prefix" in run(folder, capsys)[1]


def test_a_leading_zero_folder_is_a_gap(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {})
    (folder / "FR-07").mkdir()
    (folder / "FR-07" / "FR_07_FEATURE.html").write_text(page(7, "OPEN", "x"), encoding="utf-8")
    assert "FR7 folder" in run(folder, capsys)[1]


def test_no_project_md_is_a_gap(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {8: page(8, "OPEN", "x")})
    (folder / "PROJECT.md").unlink()
    assert "doc project" in run(folder, capsys)[1]


def test_nested_fields_and_link_targets_are_read(tmp_path: Path, capsys: object) -> None:
    html = page(7, "RESOLVED", "x", pr="").replace(
        '<p data-field="pr"></p>',
        '<span data-field="pr"><a href="https://github.com/djdk-inc/app/pull/9">PR</a></span>',
    )
    code, out = run(product(tmp_path, {7: html}, evals=(7,)), capsys)
    assert code == 0, out


def test_with_no_argument_both_layouts_are_read(tmp_path: Path, capsys: object, monkeypatch: object) -> None:
    folder = product(tmp_path, {8: page(8, "OPEN", "x")})
    (folder.parent / "PRODUCT.md").write_text("# App\n", encoding="utf-8")
    monkeypatch.chdir(folder.parent)  # type: ignore[attr-defined]
    out = run_default(capsys)
    assert "PRODUCT.md" in out and "PRODUCT/" in out


def run_default(capsys: object) -> str:
    main([])
    return capsys.readouterr().out  # type: ignore[attr-defined]


def test_a_reserved_number_passes_and_is_not_indexed(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {8: page(8, "OPEN", "x")})
    (folder / "FR-9").mkdir()
    (folder / "FR-9" / ".reserved").write_text("", encoding="utf-8")
    code, out = run(folder, capsys)
    assert code == 0, out
    assert "FR-9" not in (folder / "README.md").read_text(encoding="utf-8")


def test_an_empty_folder_without_the_reserve_marker_is_a_gap(tmp_path: Path, capsys: object) -> None:
    folder = product(tmp_path, {})
    (folder / "FR-9").mkdir()
    assert "FR9 feature" in run(folder, capsys)[1]


def test_in_progress_needs_its_group(tmp_path: Path, capsys: object) -> None:
    out = run(product(tmp_path, {9: page(9, "IN PROGRESS", "x", {"group": ""})}, evals=(9,)), capsys)[1]
    assert "FR9 group" in out


OWNERS = "# App\n\n## Owner inputs\n\n1. Sign in to Resy once (FR8): waiting\n2. Create secret resy-key (FR8): given\n\n## Data\n\n3. not an owner input\n"


def owner_folder(tmp_path: Path, project: str, dependencies: str = "owner input 1, Claude sets it up") -> Path:
    folder = product(tmp_path, {8: page(8, "OPEN", "x", {"dependencies": dependencies})})
    (folder / "PROJECT.md").write_text(project, encoding="utf-8")
    return folder


def test_owner_inputs_that_name_their_fr_and_status_pass(tmp_path: Path, capsys: object) -> None:
    code, out = run(owner_folder(tmp_path, OWNERS), capsys)
    assert code == 0, out


def test_an_owner_input_with_no_status_or_fr_is_a_gap(tmp_path: Path, capsys: object) -> None:
    out = run(owner_folder(tmp_path, OWNERS.replace(" (FR8): waiting", "")), capsys)[1]
    assert "owner1 status" in out and "owner1 fr" in out


def test_an_owner_input_naming_a_missing_fr_is_a_gap(tmp_path: Path, capsys: object) -> None:
    assert (
        "owner2 fr: FR5" in run(owner_folder(tmp_path, OWNERS.replace("resy-key (FR8)", "resy-key (FR5)")), capsys)[1]
    )


def test_a_dependency_on_an_unlisted_owner_input_is_a_gap(tmp_path: Path, capsys: object) -> None:
    assert "FR8 dependencies" in run(owner_folder(tmp_path, OWNERS, "owner input 4"), capsys)[1]


def test_known_entries_for_the_other_layout_are_left_to_it(tmp_path: Path, capsys: object) -> None:
    # development holds FR1 to FR30 in PRODUCT.md, with known gaps, and FR31 on in PRODUCT/: one shared known list.
    folder = product(tmp_path, {31: page(31, "OPEN", "Sort Pears")})
    (folder.parent / "pyproject.toml").write_text(
        '[tool.frlint]\nknown = ["FR2 live-eval", "FR31 sketch"]\n', encoding="utf-8"
    )
    code, out = run(folder, capsys)
    assert code == 1, out
    assert "FR2 live-eval" not in out
    assert "FR31 sketch: fixed" in out
