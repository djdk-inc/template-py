import json
import os
import subprocess
from pathlib import Path
from typing import cast

import pytest

from scripts.gate import (
    COMMITS,
    ROOT,
    SEMGREP_RULES,
    STEP_ENV,
    commit_record,
    full_plan,
    plan_for,
    pushed_commits,
    pushed_ranges,
    semgrep,
    skipped,
)

AT = "@"
CANARIES = {
    "personal-email-address": f"author: someone <someone{AT}gmail.com>\n",
    "home-directory-path": "/".join(("", "Users", "someone", "project")) + "\n",
}
CLEAN = f"author: owner <5825474+owner{AT}users.noreply.github.com>\ncommitter: Claude <noreply{AT}anthropic.com>\n"


def scan(path: Path, owner: Path) -> tuple[int, list[str]]:
    (step,) = semgrep([str(path)], SEMGREP_RULES, owner)
    result = subprocess.run(
        [*step.cmd, "--json"], cwd=ROOT, env={**os.environ, **STEP_ENV}, capture_output=True, text=True, check=False
    )
    hits = cast(list[dict[str, str]], json.loads(result.stdout)["results"])
    return result.returncode, sorted({hit["check_id"].rsplit(".", 1)[-1] for hit in hits})


def test_every_identity_rule_flags_its_canary_and_a_noreply_identity_passes(tmp_path: Path) -> None:
    rules = SEMGREP_RULES.read_text(encoding="utf-8")
    assert sorted(line.split("id:")[1].strip() for line in rules.splitlines() if "- id:" in line) == sorted(CANARIES)
    missing = tmp_path / "no-owner-rules.yml"
    for rule, text in CANARIES.items():
        canary = tmp_path / f"{rule}.md"
        canary.write_text(text)
        code, rules_hit = scan(canary, missing)
        assert (code != 0, rules_hit) == (True, [rule])
    clean = tmp_path / "clean.md"
    clean.write_text(CLEAN)
    assert scan(clean, missing) == (0, [])


def test_the_owners_private_rules_join_the_scan_and_their_absence_is_named(tmp_path: Path) -> None:
    owner = tmp_path / "owner.yml"
    owner.write_text(
        "rules:\n  - id: owner-identity\n    languages: [generic]\n    severity: ERROR\n"
        "    message: names the owner\n    pattern-regex: (?i)\\bjane roe\\b\n"
    )
    canary = tmp_path / "notes.md"
    canary.write_text("Written by Jane Roe.\n")
    code, rules_hit = scan(canary, owner)
    assert (code != 0, rules_hit) == (True, ["owner-identity"])
    assert skipped(SEMGREP_RULES, owner) == []
    assert skipped(SEMGREP_RULES, tmp_path / "absent.yml") == [("owner rules", tmp_path / "absent.yml")]


def test_a_documents_only_push_is_scanned_with_its_commits() -> None:
    plan = plan_for(("README.md", "docs/README.md"), False, ranges=[("origin/main", "HEAD")])
    assert plan.selection == "documents"
    step = next(step for step in plan.steps if step.name == "semgrep")
    assert [step.name for step in plan.steps] == ["mirror", "pins", "frgroup", "semgrep"]
    assert step.cmd[-3:] == ("README.md", "docs/README.md", "work/gate/commits.txt")


def test_the_commit_record_holds_every_author_and_committer(tmp_path: Path) -> None:
    count = int(subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout)
    assert pushed_commits("refs/heads/no-such-base", "HEAD").count("\nauthor: ") + 1 >= count
    record = tmp_path / "commits.txt"
    commit_record([("refs/heads/no-such-base", "HEAD")], record)
    text = record.read_text()
    assert text.count("author: ") == count
    assert text.count("committer: ") == count


def record_state() -> tuple[int, bytes] | None:
    return (COMMITS.stat().st_mtime_ns, COMMITS.read_bytes()) if COMMITS.exists() else None


def test_building_a_plan_leaves_the_pushed_commit_record_alone() -> None:
    before = record_state()
    plan_for(("README.md",), False)
    plan_for(("src/python/main.py",), False)
    full_plan(())
    assert record_state() == before, "a plan built by a concurrent test blanked the record the gate's semgrep scans"


def commit_msg_hook(message: Path, email: str) -> subprocess.CompletedProcess[str]:
    env = os.environ | {
        f"GIT_{role}_{part}": value
        for role in ("AUTHOR", "COMMITTER")
        for part, value in (("NAME", "someone"), ("EMAIL", email))
    }
    return subprocess.run(
        [str(ROOT / ".venv" / "bin" / "lefthook"), "run", "commit-msg", str(message)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_commit_msg_hook_rejects_a_personal_identity_even_on_an_empty_commit(tmp_path: Path) -> None:
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("an empty commit\n")
    personal = commit_msg_hook(message, f"someone{AT}gmail.com")
    assert personal.returncode != 0, personal.stdout
    clean = commit_msg_hook(message, f"5825474+owner{AT}users.noreply.github.com")
    assert clean.returncode == 0, clean.stdout + clean.stderr


def test_a_branchs_first_push_scans_the_identity_of_its_new_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    (tmp_path / "objects").mkdir()
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(tmp_path / "objects"))
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", f"{common}/objects")
    personal = {
        f"GIT_{role}_{part}": value
        for role in ("AUTHOR", "COMMITTER")
        for part, value in (("NAME", "someone"), ("EMAIL", f"someone{AT}gmail.com"))
    }
    sha = subprocess.run(
        ["git", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "first push"],
        cwd=ROOT,
        env=os.environ | personal,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    ranges = pushed_ranges(f"refs/heads/work/new {sha} refs/heads/work/new {'0' * 40}\n", "HEAD")
    assert ranges == [("HEAD", sha)]
    record = tmp_path / "commits.txt"
    commit_record([("HEAD", sha)], record)
    assert record.read_text().count("author: ") == 1
    code, rules_hit = scan(record, tmp_path / "absent.yml")
    assert (code != 0, rules_hit) == (True, ["personal-email-address"])
