"""The fan-out manifest's cases (fanout/cases.toml, check = "manifest") through the real CLI, and `mark`."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from fanout import manifest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = tomllib.loads((HERE.parent / "cases.toml").read_text())
BASE: dict[str, Any] = json.loads(CASES["manifest_base"])
MANIFEST = [c for c in CASES["case"] if c["input"]["check"] == "manifest"]


def build(edits: dict[str, Any]) -> dict[str, Any]:
    doc = copy.deepcopy(BASE)
    for path, value in edits.items():
        if path == "+groups":
            doc["groups"].append({**copy.deepcopy(BASE["groups"][0]), **value})
            continue
        *parents, leaf = path.split(".")
        node: Any = doc
        for part in parents:
            node = cast(Any, node[int(part)] if isinstance(node, list) else node[part])
        node[leaf] = value
    return doc


def fanout(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-m", "fanout", *args], env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("case", MANIFEST, ids=[c["name"] for c in MANIFEST])
def test_manifest_case(case: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "shopping.json"
    path.write_text(json.dumps(build(case["input"]["set"])))
    if "pending" in case["input"]:
        result = fanout("manifest", "pending", "--dir", str(tmp_path))
        assert result.returncode == 0, result.stdout
        assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == case["input"]["pending"]
        return
    result = fanout("manifest", "validate", str(path))
    assert result.returncode == {"pass": 0, "deny": 1}[case["expect"]], result.stdout


def test_a_manifest_is_named_after_its_repo(tmp_path: Path) -> None:
    path = tmp_path / "groceries.json"
    path.write_text(json.dumps(BASE))
    assert fanout("manifest", "validate", str(path)).returncode == 1


def test_pending_skips_an_invalid_manifest_and_fails(tmp_path: Path) -> None:
    (tmp_path / "shopping.json").write_text(json.dumps(BASE))
    (tmp_path / "trips.json").write_text("{")
    result = fanout("manifest", "pending", "--dir", str(tmp_path))
    assert result.returncode == 1
    assert [json.loads(line)["id"] for line in result.stdout.splitlines() if line.startswith("{")] == ["walmart"]


def test_pending_reads_only_the_manifests_directly_in_its_folder(tmp_path: Path) -> None:
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "shopping.json").write_text(json.dumps(BASE))
    result = fanout("manifest", "pending", "--dir", str(tmp_path))
    assert (result.returncode, result.stdout) == (0, "")


def test_pending_names_the_file_of_a_manifest_that_parses_but_is_invalid(tmp_path: Path) -> None:
    (tmp_path / "shopping.json").write_text(json.dumps(BASE))
    (tmp_path / "trips.json").write_text(manifest.skeleton("djdk-inc/trips", "lead"))
    result = fanout("manifest", "pending", "--dir", str(tmp_path))
    assert result.returncode == 1
    skipped = [line for line in result.stdout.splitlines() if line.startswith("skipped")]
    assert skipped and all(line.startswith("skipped trips.json: ") for line in skipped)
    assert [json.loads(line)["id"] for line in result.stdout.splitlines() if line.startswith("{")] == ["walmart"]


def test_mark_records_the_session_and_takes_the_group_out_of_pending(tmp_path: Path) -> None:
    path = tmp_path / "shopping.json"
    path.write_text(json.dumps(BASE))
    assert fanout("manifest", "mark", str(path), "walmart", "--state", "started", "--session", "cse_1").returncode == 0
    doc = json.loads(path.read_text())
    assert [(g["id"], g["state"], g["session"]) for g in doc["groups"]][1] == ("walmart", "started", "cse_1")
    assert fanout("manifest", "pending", "--dir", str(tmp_path)).stdout == ""


def test_mark_refuses_a_change_that_breaks_the_manifest(tmp_path: Path) -> None:
    path = tmp_path / "shopping.json"
    path.write_text(json.dumps(BASE))
    before = path.read_text()
    assert fanout("manifest", "mark", str(path), "walmart", "--state", "started").returncode == 1
    assert path.read_text() == before


def test_concurrent_marks_keep_both_changes(tmp_path: Path) -> None:
    from fanout.manifest import mark

    doc = build(
        {"+groups": {"id": "third", "branch": "claude/third", "frs": ["FR9"], "touches": ["docs/**"], "state": "open"}}
    )
    path = tmp_path / "shopping.json"
    path.write_text(json.dumps(doc))
    errors: list[list[str]] = []

    def marker(group: str) -> None:
        errors.append(mark(path, group, "started", f"s-{group}"))

    threads = [threading.Thread(target=marker, args=(g,)) for g in ("walmart", "third")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [[], []]
    states = {g["id"]: (g["state"], g["session"]) for g in json.loads(path.read_text())["groups"]}
    assert states["walmart"] == ("started", "s-walmart") and states["third"] == ("started", "s-third")


def test_concurrent_marks_from_separate_processes_keep_both_changes(tmp_path: Path) -> None:
    doc = build(
        {"+groups": {"id": "third", "branch": "claude/third", "frs": ["FR9"], "touches": ["docs/**"], "state": "open"}}
    )
    path = tmp_path / "shopping.json"
    path.write_text(json.dumps(doc))
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    runs = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "fanout",
                "manifest",
                "mark",
                str(path),
                g,
                "--state",
                "started",
                "--session",
                f"s-{g}",
            ],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        )
        for g in ("walmart", "third")
    ]
    assert [r.wait(timeout=30) for r in runs] == [0, 0]
    states = {g["id"]: (g["state"], g["session"]) for g in json.loads(path.read_text())["groups"]}
    assert states["walmart"] == ("started", "s-walmart") and states["third"] == ("started", "s-third")


def test_the_skeleton_is_refused_until_filled(tmp_path: Path) -> None:
    made = fanout("manifest", "new", "djdk-inc/shopping", "--lead", "Shopping lead")
    assert made.returncode == 0
    path = tmp_path / "shopping.json"
    path.write_text(made.stdout)
    assert fanout("manifest", "validate", str(path)).returncode == 1


def test_the_misnamed_file_is_reported_with_every_other_problem(tmp_path: Path) -> None:
    path = tmp_path / "groceries.json"
    doc = json.loads(json.dumps(BASE))
    doc["groups"][1]["frs"] = ["FR05"]
    path.write_text(json.dumps(doc))
    result = fanout("manifest", "validate", str(path))
    assert result.returncode == 1
    assert "name it after its repo" in result.stdout and "FR05" in result.stdout


def test_mark_refreshes_updated(tmp_path: Path) -> None:
    path = tmp_path / "shopping.json"
    doc = json.loads(json.dumps(BASE))
    doc["updated"] = "2026-01-01T00:00:00Z"
    path.write_text(json.dumps(doc))
    assert fanout("manifest", "mark", str(path), "walmart", "--state", "blocked").returncode == 0
    assert json.loads(path.read_text())["updated"] != "2026-01-01T00:00:00Z"


def git_in(cwd: Path, *args: str) -> None:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *ident, *args], cwd=cwd, check=True, capture_output=True)


def test_live_finds_an_open_fr_no_group_covers_and_a_started_branch_not_on_origin(tmp_path: Path) -> None:
    from fanout import live

    origin, work = tmp_path / "origin.git", tmp_path / "ws" / "shopping"
    git_in(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git_in(tmp_path, "clone", "-q", str(origin), str(work))
    sections = [("5", "open"), ("6", "open (built)"), ("11", "open"), ("9", "done")]
    product = "".join(f"### FR-{n}: x\n\n- **Status:** {s}\n\n" for n, s in sections)
    (work / "PRODUCT.md").write_text(product)
    git_in(work, "add", ".")
    git_in(work, "commit", "-qm", "seed")
    git_in(work, "push", "-q", "origin", "main", "main:claude/sheet")
    git_in(work, "fetch", "-q", "origin")
    folder = tmp_path / "fanout"
    folder.mkdir()
    (folder / "shopping.json").write_text(json.dumps(BASE))
    args = ["--dir", str(folder), str(tmp_path / "ws")]
    assert live.main(args) == 0
    (work / "PRODUCT.md").write_text(product + "### FR-77: y\n\n- **Status:** open\n")
    git_in(work, "commit", "-qam", "more")
    git_in(work, "push", "-q", "origin", "main")
    git_in(work, "fetch", "-q", "origin")
    assert live.main(args) == 1
    git_in(work, "push", "-q", "origin", "--delete", "claude/sheet")
    git_in(work, "fetch", "-q", "--prune", "origin")
    assert live.against_repo(BASE, work) == [
        "FR77 is open on main but in no group",
        "sheet: branch claude/sheet is not on origin",
    ]
