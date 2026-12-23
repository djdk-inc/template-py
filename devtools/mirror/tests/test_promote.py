"""FR-4: a version enters when its checks pass, with no age hold and no override, the closure whole or not at all."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import mirror.promote
from mirror import Approval, Key, check, load, locks, main, save
from mirror.promote import Release, npm_release_of, promote, pypi_release_of

FIXTURES = Path(__file__).resolve().parent / "fixtures"

NOW = datetime(2026, 12, 13, tzinfo=UTC)

UV_LOCK = """version = 1
requires-python = ">=3.12"

[[package]]
name = "requests"
version = "2.34.2"
source = { registry = "https://pypi.org/simple" }
wheels = [{ url = "https://files.pythonhosted.org/packages/cc/requests.whl", hash = "sha256:req" }]

[[package]]
name = "urllib3"
version = "2.6.0"
source = { registry = "https://pypi.org/simple" }
wheels = [{ url = "https://files.pythonhosted.org/packages/dd/urllib3.whl", hash = "sha256:url" }]
"""

BUN_LOCK = """{
  "lockfileVersion": 1,
  "packages": {
    "zod": ["zod@4.6.7", "", {}, "sha512-zod"],
  },
}
"""


def clean(k: Key) -> Release:
    return Release(
        True,
        {
            "sha256:req": NOW - timedelta(days=30),
            "sha256:url": NOW - timedelta(days=9),
            "sha512-zod": NOW - timedelta(days=8),
        },
    )


def with_(k: Key, change: Key, release: Release) -> Release:
    return release if k == change else clean(k)


def root_of(tmp: Path) -> Path:
    (tmp / "uv.lock").write_text(UV_LOCK)
    (tmp / "bun.lock").write_text(BUN_LOCK)
    return tmp


URLLIB3: Key = ("pypi", "urllib3", "2.6.0")


def test_a_clean_closure_is_approved_whole_and_then_checks_green(tmp_path: Path) -> None:
    root = root_of(tmp_path)
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(locks(root), approved, clean)
    assert problems == []
    assert added == [("npm", "zod", "4.6.7"), ("pypi", "requests", "2.34.2"), URLLIB3]
    assert check(root, approved) == []


def refused(tmp: Path, release: Release) -> list[str]:
    approved = {("pypi", "requests", "2.34.2"): Approval("pypi", "requests", "2.34.2", {"sha256:req"})}
    problems, added, _ = promote(locks(root_of(tmp)), approved, lambda k: with_(k, URLLIB3, release))
    assert added == []
    assert set(approved) == {("pypi", "requests", "2.34.2")}
    return problems


def test_an_advised_version_is_refused_naming_the_advisory(tmp_path: Path) -> None:
    advised = Release(True, {"sha256:url": NOW - timedelta(days=60)}, advisories=["GHSA-abcd"])
    assert refused(tmp_path, advised) == ["refused urllib3 2.6.0 (pypi): advisory GHSA-abcd"]


def test_a_yanked_version_is_refused(tmp_path: Path) -> None:
    yanked = Release(True, {"sha256:url": NOW - timedelta(days=60)}, yanked="broken wheel")
    assert refused(tmp_path, yanked) == ["refused urllib3 2.6.0 (pypi): yanked: broken wheel"]


def test_a_malware_version_is_refused(tmp_path: Path) -> None:
    bad = Release(True, {"sha256:url": NOW - timedelta(days=60)}, malware=["MAL-2026-1"])
    assert refused(tmp_path, bad) == ["refused urllib3 2.6.0 (pypi): malware report MAL-2026-1"]


def test_a_pulled_version_is_refused(tmp_path: Path) -> None:
    assert refused(tmp_path, Release(False)) == [
        "refused urllib3 2.6.0 (pypi): not served by its registry (pulled or never published)"
    ]


def test_a_lock_hash_the_registry_does_not_serve_is_refused(tmp_path: Path) -> None:
    tampered = Release(True, {"sha256:other": NOW - timedelta(days=60)})
    assert refused(tmp_path, tampered) == [
        "refused urllib3 2.6.0 (pypi): lock hash not served by the registry: sha256:url"
    ]


def test_a_version_published_today_is_approved_when_its_checks_pass(tmp_path: Path) -> None:
    fresh = Release(True, {"sha256:url": NOW})
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(locks(root_of(tmp_path)), approved, lambda k: with_(k, URLLIB3, fresh))
    assert problems == []
    assert URLLIB3 in added


def test_the_cli_takes_no_override_or_age_option(tmp_path: Path) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    for extra in (["--override", "urllib3==2.6.0:x"], ["--days", "7"]):
        with pytest.raises(SystemExit):
            main(["promote", str(root / "uv.lock"), *extra])


def test_the_cli_dry_run_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save({}, path)
    monkeypatch.setattr(mirror.promote, "registry", clean)
    assert main(["promote", str(root / "uv.lock"), "--dry-run", "--approved", str(path)]) == 0
    assert load(path) == {}
    assert main(["promote", str(root / "uv.lock"), "--approved", str(path)]) == 0
    assert set(load(path)) == {("pypi", "requests", "2.34.2"), URLLIB3}


def test_an_npm_malware_advisory_in_the_bulk_response_is_malware_not_an_advisory() -> None:
    bulk = json.loads((FIXTURES / "npm-bulk-advisories.json").read_text())
    packument = {"versions": {"0.1.1": {"dist": {"integrity": "sha512-f"}}}, "time": {"0.1.1": "2018-09-05T00:00:00Z"}}
    bad = npm_release_of(("npm", "flatmap-stream", "0.1.1"), packument, bulk)
    assert bad.malware == ["GHSA-9x64-5r7x-2q53", "GHSA-mh6f-8j2x-4483"]
    assert list(bad.advisories) == []
    packument = {
        "versions": {"4.17.20": {"dist": {"integrity": "sha512-l"}}},
        "time": {"4.17.20": "2020-08-13T00:00:00Z"},
    }
    advised = npm_release_of(("npm", "lodash", "4.17.20"), packument, bulk)
    assert advised.malware == []
    assert "GHSA-35jh-r3h4-6jhm" in advised.advisories


def test_an_npm_malware_version_is_refused(tmp_path: Path) -> None:
    bulk = json.loads((FIXTURES / "npm-bulk-advisories.json").read_text())
    lock = BUN_LOCK.replace(
        '"zod": ["zod@4.6.7", "", {}, "sha512-zod"]', '"fs": ["flatmap-stream@0.1.1", "", {}, "sha512-f"]'
    )
    (tmp_path / "bun.lock").write_text(lock)
    packument = {"versions": {"0.1.1": {"dist": {"integrity": "sha512-f"}}}, "time": {"0.1.1": "2018-09-05T00:00:00Z"}}
    problems, added, _ = promote(
        [tmp_path / "bun.lock"],
        {},
        lambda k: npm_release_of(k, packument, bulk),
    )
    assert added == []
    assert problems[0].startswith("refused flatmap-stream 0.1.1 (npm): malware report GHSA-9x64-5r7x-2q53")


def test_a_pypi_mal_id_is_malware_and_its_other_ids_are_advisories() -> None:
    release = pypi_release_of(json.loads((FIXTURES / "pypi-release-with-malware.json").read_text()))
    assert release.malware == ["MAL-2026-0001"]
    assert list(release.advisories) == ["GHSA-9wx4-h78v-vm56"]
    assert set(release.uploaded) == {"sha256:58cd2187c01e70e6e26505bca751777aa9f2ee0b7f4300988b709f44e013003f"}


def test_a_failed_dry_run_lists_what_would_be_approved_beside_what_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save({}, path)
    advised = Release(True, {"sha256:url": NOW - timedelta(days=2)}, advisories=["GHSA-abcd"])

    def lookup(k: Key) -> Release:
        return with_(k, URLLIB3, advised)

    monkeypatch.setattr(mirror.promote, "registry", lookup)
    assert main(["promote", str(root / "uv.lock"), str(root / "bun.lock"), "--dry-run", "--approved", str(path)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "mirror: would approve zod 4.6.7 (npm)" in lines
    assert "mirror: would approve requests 2.34.2 (pypi)" in lines
    assert "mirror: refused urllib3 2.6.0 (pypi): advisory GHSA-abcd" in lines
    assert not any("would approve urllib3" in line for line in lines)
    assert load(path) == {}


def test_promote_writes_new_approvals_into_the_repo_and_check_reads_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = root_of(tmp_path)
    monkeypatch.setattr(mirror.promote, "registry", clean)
    assert main(["check", str(root)]) == 1
    assert main(["promote", str(root / "uv.lock"), str(root / "bun.lock"), "--root", str(root)]) == 0
    local = load(root / "mirror-approved.jsonl")
    assert URLLIB3 in local
    assert main(["check", str(root)]) == 0
