"""FR-4: a new version enters only after its cooldown and checks, the closure whole or not at all."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import mirror.promote
from mirror import Approval, Key, check, load, locks, main, save, scan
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
    problems, added, _ = promote(locks(root), approved, {}, clean, NOW)
    assert problems == []
    assert added == [("npm", "zod", "4.6.7"), ("pypi", "requests", "2.34.2"), URLLIB3]
    assert check(root, approved) == []


def refused(tmp: Path, release: Release) -> list[str]:
    approved = {("pypi", "requests", "2.34.2"): Approval("pypi", "requests", "2.34.2", {"sha256:req"})}
    problems, added, _ = promote(locks(root_of(tmp)), approved, {}, lambda k: with_(k, URLLIB3, release), NOW)
    assert added == []
    assert set(approved) == {("pypi", "requests", "2.34.2")}
    return problems


def test_a_six_day_old_version_is_refused_with_its_date_and_nothing_is_approved(tmp_path: Path) -> None:
    young = Release(True, {"sha256:url": NOW - timedelta(days=6)})
    assert refused(tmp_path, young) == ["refused urllib3 2.6.0 (pypi): published 2026-12-07, under the 7-day cooldown"]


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


def test_an_override_keeps_one_version_with_its_reason_and_scan_stays_quiet(tmp_path: Path) -> None:
    root = root_of(tmp_path)
    advised = Release(True, {"sha256:url": NOW - timedelta(days=3)}, advisories=["GHSA-abcd"])
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(
        locks(root), approved, {"urllib3==2.6.0": "hotfix David reviewed"}, lambda k: with_(k, URLLIB3, advised), NOW
    )
    assert problems == []
    assert URLLIB3 in added
    record = approved[URLLIB3].accepted
    assert record is not None
    assert record["reason"] == "hotfix David reviewed"
    assert record["advisories"] == ["GHSA-abcd"]
    assert any("cooldown" in r for r in record["overrode"])
    assert scan(approved, lambda keys: {k: ["GHSA-abcd"] if k == URLLIB3 else [] for k in keys}) == []


def test_the_cli_dry_run_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save({}, path)
    monkeypatch.setattr(mirror.promote, "registry", clean)
    monkeypatch.setattr(mirror.promote, "now_utc", lambda: NOW)
    assert main(["promote", str(root / "uv.lock"), "--dry-run", "--approved", str(path)]) == 0
    assert load(path) == {}
    assert main(["promote", str(root / "uv.lock"), "--approved", str(path)]) == 0
    assert set(load(path)) == {("pypi", "requests", "2.34.2"), URLLIB3}


def at_age(tmp: Path, age: timedelta) -> tuple[list[str], list[Key]]:
    release = Release(True, {"sha256:url": NOW - age})
    problems, added, _ = promote(locks(root_of(tmp)), {}, {}, lambda k: with_(k, URLLIB3, release), NOW)
    return problems, added


def test_the_six_day_edge_is_refused(tmp_path: Path) -> None:
    problems, added = at_age(tmp_path, timedelta(days=7) - timedelta(seconds=1))
    assert added == []
    assert problems == ["refused urllib3 2.6.0 (pypi): published 2026-12-06, under the 7-day cooldown"]


def test_the_seven_day_edge_is_approved(tmp_path: Path) -> None:
    problems, added = at_age(tmp_path, timedelta(days=7))
    assert problems == []
    assert URLLIB3 in added


@pytest.mark.parametrize("days", [0, 1, 6])
def test_days_below_the_cooldown_are_refused_and_nothing_is_approved(tmp_path: Path, days: int) -> None:
    approved: dict[Key, Approval] = {}
    problems, added, passing = promote(locks(root_of(tmp_path)), approved, {}, clean, NOW, days)
    assert (added, passing, approved) == ([], [], {})
    assert problems == [f"--days {days} is under the 7-day cooldown, which is policy; --days only raises it"]


def test_days_above_the_cooldown_raise_it(tmp_path: Path) -> None:
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(locks(root_of(tmp_path)), approved, {}, clean, NOW, 10)
    assert added == []
    assert any("urllib3 2.6.0 (pypi): published 2026-12-04, under the 10-day cooldown" in p for p in problems)


def test_the_cli_refuses_days_below_the_cooldown_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save({}, path)
    monkeypatch.setattr(mirror.promote, "registry", clean)
    monkeypatch.setattr(mirror.promote, "now_utc", lambda: NOW)
    assert main(["promote", str(root / "uv.lock"), "--days", "1", "--approved", str(path)]) == 1
    assert load(path) == {}


@pytest.mark.parametrize("reason", ["", "   "])
def test_an_override_without_a_reason_is_refused(tmp_path: Path, reason: str) -> None:
    young = Release(True, {"sha256:url": NOW - timedelta(days=3)})
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(
        locks(root_of(tmp_path)), approved, {"urllib3==2.6.0": reason}, lambda k: with_(k, URLLIB3, young), NOW
    )
    assert added == []
    assert approved == {}
    assert problems[0] == "override urllib3==2.6.0 gives no reason; say why it is kept"


def test_the_cli_refuses_an_override_with_no_reason_given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "r").mkdir()
    root = root_of(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save({}, path)
    monkeypatch.setattr(mirror.promote, "registry", clean)
    monkeypatch.setattr(mirror.promote, "now_utc", lambda: NOW)
    assert main(["promote", str(root / "uv.lock"), "--override", "urllib3==2.6.0", "--approved", str(path)]) == 1
    assert load(path) == {}


UNLIFTABLE = [
    (Release(True, {"sha256:url": NOW - timedelta(days=60)}, malware=["MAL-2026-1"]), "malware report MAL-2026-1"),
    (Release(False), "not served by its registry"),
    (Release(True, {"sha256:other": NOW - timedelta(days=60)}), "lock hash not served by the registry"),
    (Release(True, {"sha256:url": NOW - timedelta(days=60)}, yanked="broken"), "yanked: broken"),
]


@pytest.mark.parametrize(("release", "why"), UNLIFTABLE, ids=[w for _, w in UNLIFTABLE])
def test_an_override_never_lifts_malware_a_pulled_version_a_tampered_hash_or_a_yank(
    tmp_path: Path, release: Release, why: str
) -> None:
    approved: dict[Key, Approval] = {}
    problems, added, _ = promote(
        locks(root_of(tmp_path)),
        approved,
        {"urllib3==2.6.0": "David reviewed it"},
        lambda k: with_(k, URLLIB3, release),
        NOW,
    )
    assert added == []
    assert approved == {}
    assert len(problems) == 1
    assert problems[0].startswith("refused urllib3 2.6.0 (pypi): ")
    assert f"an override cannot lift {why}" in problems[0]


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


def test_an_npm_malware_version_is_refused_even_with_an_override(tmp_path: Path) -> None:
    bulk = json.loads((FIXTURES / "npm-bulk-advisories.json").read_text())
    lock = BUN_LOCK.replace(
        '"zod": ["zod@4.6.7", "", {}, "sha512-zod"]', '"fs": ["flatmap-stream@0.1.1", "", {}, "sha512-f"]'
    )
    (tmp_path / "bun.lock").write_text(lock)
    packument = {"versions": {"0.1.1": {"dist": {"integrity": "sha512-f"}}}, "time": {"0.1.1": "2018-09-05T00:00:00Z"}}
    problems, added, _ = promote(
        [tmp_path / "bun.lock"],
        {},
        {"flatmap-stream==0.1.1": "David reviewed it"},
        lambda k: npm_release_of(k, packument, bulk),
        NOW,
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
    young = Release(True, {"sha256:url": NOW - timedelta(days=2)})

    def lookup(k: Key) -> Release:
        return with_(k, URLLIB3, young)

    monkeypatch.setattr(mirror.promote, "registry", lookup)
    monkeypatch.setattr(mirror.promote, "now_utc", lambda: NOW)
    assert main(["promote", str(root / "uv.lock"), str(root / "bun.lock"), "--dry-run", "--approved", str(path)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "mirror: would approve zod 4.6.7 (npm)" in lines
    assert "mirror: would approve requests 2.34.2 (pypi)" in lines
    assert "mirror: refused urllib3 2.6.0 (pypi): published 2026-12-11, under the 7-day cooldown" in lines
    assert not any("would approve urllib3" in line for line in lines)
    assert load(path) == {}
