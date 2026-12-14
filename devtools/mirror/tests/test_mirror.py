"""FR-3: a lock that names anything outside the approved set fails; seeding refuses versions with advisories."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from mirror import APPROVED, Approval, Key, check, load, locks, main, npm_in_range, save, scan, seed

UV_LOCK = """version = 1
requires-python = ">=3.12"

[[package]]
name = "Requests"
version = "2.34.2"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.pythonhosted.org/packages/aa/requests-2.34.2.tar.gz", hash = "sha256:aaa" }
wheels = [{ url = "https://files.pythonhosted.org/packages/bb/requests-2.34.2-py3-none-any.whl", hash = "sha256:bbb" }]

[[package]]
name = "app"
version = "0.1.0"
source = { editable = "." }
"""

BUN_LOCK = """{
  "lockfileVersion": 1,
  "workspaces": {
    "": { "name": "web" },
    "sdk": { "name": "@hatch/space-sdk" },
  },
  "packages": {
    "zod": ["zod@4.6.6", "", {}, "sha512-zzz"],
    "sdk": ["@hatch/space-sdk@file:./sdk", {}],
  },
}
"""


def repo(tmp: Path, uv: str = UV_LOCK, bun: str | None = BUN_LOCK) -> Path:
    (tmp / "uv.lock").write_text(uv)
    if bun is not None:
        (tmp / "web").mkdir()
        (tmp / "web" / "bun.lock").write_text(bun)
    return tmp


def none(keys: Sequence[Key]) -> dict[Key, list[str]]:
    return {k: [] for k in keys}


def approved_for(tmp: Path) -> dict[Key, Approval]:
    approved: dict[Key, Approval] = {}
    assert seed(locks(tmp), approved, {}, none) == []
    return approved


def test_a_lock_of_only_approved_versions_and_hashes_is_green(tmp_path: Path) -> None:
    root = repo(tmp_path)
    assert check(root, approved_for(root)) == []


def test_an_unapproved_version_is_named(tmp_path: Path) -> None:
    root = repo(tmp_path)
    approved = approved_for(root)
    (root / "uv.lock").write_text(UV_LOCK.replace("2.34.2", "2.35.0"))
    assert check(root, approved) == ["uv.lock: requests 2.35.0 is not approved (run mirror promote)"]


def test_a_changed_hash_is_named(tmp_path: Path) -> None:
    root = repo(tmp_path)
    approved = approved_for(root)
    (root / "web" / "bun.lock").write_text(BUN_LOCK.replace("sha512-zzz", "sha512-evil"))
    assert check(root, approved) == ["web/bun.lock: zod 4.6.6 has files whose hashes were never approved"]


def test_a_git_source_is_refused(tmp_path: Path) -> None:
    git = UV_LOCK + '\n[[package]]\nname = "tool"\nversion = "1.0"\nsource = { git = "https://github.com/x/tool" }\n'
    root = repo(tmp_path, git, None)
    problems = check(root, {})
    assert any("tool comes from git" in p for p in problems)


def test_seeding_refuses_a_version_with_an_advisory_unless_accepted(tmp_path: Path) -> None:
    root = repo(tmp_path, bun=None)

    def vulnerable(keys: Sequence[Key]) -> dict[Key, list[str]]:
        return {k: ["GHSA-1"] for k in keys}

    approved: dict[Key, Approval] = {}
    assert seed(locks(root), approved, {}, vulnerable) == ["refused requests 2.34.2: GHSA-1"]
    assert approved == {}
    assert seed(locks(root), approved, {"requests==2.34.2": "unreachable here"}, vulnerable) == []
    assert approved[("pypi", "requests", "2.34.2")].accepted == {"advisories": ["GHSA-1"], "reason": "unreachable here"}


def test_scan_reports_only_advisories_not_accepted(tmp_path: Path) -> None:
    approved = {("pypi", "a", "1"): Approval("pypi", "a", "1", accepted={"advisories": ["X"], "reason": "r"})}
    assert scan(approved, lambda keys: {k: ["X"] for k in keys}) == []
    assert scan(approved, lambda keys: {k: ["X", "Y"] for k in keys}) == ["a 1 (pypi): Y"]


def test_the_approved_file_round_trips_and_the_cli_exits_red_on_a_problem(tmp_path: Path) -> None:
    (tmp_path / "r").mkdir()
    root = repo(tmp_path / "r")
    path = tmp_path / "approved.jsonl"
    save(approved_for(root), path)
    assert json.loads(path.read_text().splitlines()[0])["meta"]
    assert set(load(path)) == {("pypi", "requests", "2.34.2"), ("npm", "zod", "4.6.6")}
    assert main(["check", str(root), "--approved", str(path)]) == 0
    (root / "uv.lock").write_text(UV_LOCK.replace("2.34.2", "2.0.0"))
    assert main(["check", str(root), "--approved", str(path)]) == 1


def test_npm_ranges() -> None:
    assert npm_in_range("4.4.3", "<4.6.6")
    assert not npm_in_range("4.6.6", "<4.6.6")
    assert npm_in_range("1.2.0", ">=1.0.0 <1.3.0 || >=2.0.0 <2.1.0")
    assert not npm_in_range("1.3.0", ">=1.0.0 <1.3.0 || >=2.0.0 <2.1.0")


def test_the_shipped_approved_set_covers_this_repo() -> None:
    assert check(Path(__file__).resolve().parents[2], load(APPROVED)) == []


def uv_package(name: str, source: str) -> str:
    return f'\n[[package]]\nname = "{name}"\nversion = "1.0.0"\nsource = {{ {source} }}\n'


def test_a_uv_lock_entry_from_outside_an_approved_registry_is_refused_naming_it(tmp_path: Path) -> None:
    extra = "".join(
        [
            uv_package("vendored", 'path = "vendor/vendored-1.0.0.whl"'),
            uv_package("sibling", 'directory = "../sibling"'),
            uv_package("direct", 'url = "https://evil.example/direct-1.0.0.tar.gz"'),
            uv_package("other-index", 'registry = "https://evil.example/simple"'),
            uv_package("loose", 'editable = "../loose"'),
        ]
    )
    root = repo(tmp_path, UV_LOCK + extra, None)
    assert sorted(p.split(": ", 1)[1] for p in check(root, approved_for_clean(root))) == [
        "direct comes from url = https://evil.example/direct-1.0.0.tar.gz, not an approved registry",
        "loose comes from editable = ../loose, not an approved registry",
        "other-index comes from registry = https://evil.example/simple, not an approved registry",
        "sibling comes from directory = ../sibling, not an approved registry",
        "vendored comes from path = vendor/vendored-1.0.0.whl, not an approved registry",
    ]


def approved_for_clean(root: Path) -> dict[Key, Approval]:
    approved: dict[Key, Approval] = {}
    seed(locks(root), approved, {}, none)
    return approved


def test_the_project_itself_and_its_workspace_members_pass(tmp_path: Path) -> None:
    members = UV_LOCK + '\n[manifest]\nmembers = ["app", "lib"]\n'
    members += uv_package("lib", 'editable = "packages/lib"') + uv_package("tool", 'virtual = "packages/tool"')
    members = members.replace('members = ["app", "lib"]', 'members = ["app", "lib", "tool"]')
    root = repo(tmp_path, members, None)
    assert check(root, approved_for(root)) == []


def bun(packages: str, workspaces: str = '"": { "name": "web" }') -> str:
    return (
        f'{{\n  "lockfileVersion": 1,\n  "workspaces": {{ {workspaces} }},\n  "packages": {{\n{packages}\n  }},\n}}\n'
    )


def test_a_bun_entry_from_a_file_link_tarball_or_git_is_refused_naming_it(tmp_path: Path) -> None:
    packages = (
        '    "sdk": ["@hatch/space-sdk@file:./sdk", {}],\n'
        '    "lnk": ["lnk@link:../lnk", {}],\n'
        '    "tar": ["tar@https://evil.example/tar-1.0.0.tgz", {}, "sha512-t"],\n'
        '    "gitdep": ["gitdep@git+https://github.com/x/gitdep#abc", {}, "abc"],\n'
        '    "gh": ["gh@github:x/gh#abc", {}, "abc"],\n'
        '    "mirrored": ["mirrored@1.0.0", "https://evil.example/", {}, "sha512-m"],'
    )
    root = repo(tmp_path, UV_LOCK, bun(packages))
    assert sorted(p.split(": ", 1)[1] for p in check(root, approved_for_clean(root))) == [
        "@hatch/space-sdk@file:./sdk comes from file:./sdk, not an approved registry",
        "gh@github:x/gh#abc comes from github:x/gh#abc, not an approved registry",
        "gitdep@git+https://github.com/x/gitdep#abc comes from git+https://github.com/x/gitdep#abc, not an approved registry",
        "lnk@link:../lnk comes from link:../lnk, not an approved registry",
        "mirrored@1.0.0 comes from registry https://evil.example/, not an approved registry",
        "tar@https://evil.example/tar-1.0.0.tgz comes from https://evil.example/tar-1.0.0.tgz, not an approved registry",
    ]


def test_a_bun_workspace_member_passes(tmp_path: Path) -> None:
    packages = '    "ui": ["ui@workspace:packages/ui"],\n    "sdk": ["sdk@file:./sdk", {}],'
    lock = bun(packages, '"": { "name": "web" }, "packages/ui": { "name": "ui" }, "sdk": { "name": "sdk" }')
    root = repo(tmp_path, UV_LOCK, lock)
    assert check(root, approved_for(root)) == []


def test_a_package_lock_entry_from_outside_the_registry_is_refused_and_its_registry_entries_are_checked(
    tmp_path: Path,
) -> None:
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "web", "workspaces": ["packages/ui"]},
            "packages/ui": {"name": "ui", "version": "1.0.0"},
            "node_modules/ui": {"resolved": "packages/ui", "link": True},
            "node_modules/zod": {
                "version": "4.6.6",
                "resolved": "https://registry.npmjs.org/zod/-/zod-4.6.6.tgz",
                "integrity": "sha512-zzz",
            },
            "node_modules/local": {"resolved": "../local", "link": True},
            "node_modules/tarred": {"version": "1.0.0", "resolved": "file:vendor/tarred-1.0.0.tgz"},
            "node_modules/gitdep": {"version": "1.0.0", "resolved": "git+ssh://git@github.com/x/gitdep.git#abc"},
        },
    }
    (tmp_path / "package-lock.json").write_text(json.dumps(lock))
    (tmp_path / "uv.lock").write_text(UV_LOCK)
    approved = approved_for_clean(tmp_path)
    assert ("npm", "zod", "4.6.6") in approved
    assert sorted(p.split(": ", 1)[1] for p in check(tmp_path, approved)) == [
        "gitdep comes from git+ssh://git@github.com/x/gitdep.git#abc, not an approved registry",
        "local comes from link:../local, not an approved registry",
        "tarred comes from file:vendor/tarred-1.0.0.tgz, not an approved registry",
    ]


def test_a_file_from_another_host_is_refused_naming_it_even_when_the_version_is_approved(tmp_path: Path) -> None:
    root = repo(tmp_path, bun=None)
    approved = approved_for(root)
    evil = UV_LOCK.replace(
        'wheels = [{ url = "https://files.pythonhosted.org/packages/bb/requests-2.34.2-py3-none-any.whl"',
        'wheels = [{ url = "https://evil.example/requests-2.34.2-py3-none-any.whl"',
    )
    (root / "uv.lock").write_text(evil)
    assert check(root, approved) == [
        (
            "uv.lock: requests 2.34.2 file https://evil.example/requests-2.34.2-py3-none-any.whl comes from "
            "evil.example, not files.pythonhosted.org"
        )
    ]


def test_a_file_with_no_hash_is_refused_naming_it_even_when_the_version_is_approved(tmp_path: Path) -> None:
    root = repo(tmp_path, bun=None)
    approved = approved_for(root)
    unhashed = UV_LOCK.replace(
        'wheels = [{ url = "https://files.pythonhosted.org/packages/bb/requests-2.34.2-py3-none-any.whl", hash = "sha256:bbb" }]',
        'wheels = [{ url = "https://files.pythonhosted.org/packages/bb/requests-2.34.2-py3-none-any.whl", hash = "sha256:bbb" },'
        ' { url = "https://files.pythonhosted.org/packages/ee/requests-2.34.2-cp312-none-any.whl" }]',
    )
    assert unhashed != UV_LOCK
    (root / "uv.lock").write_text(unhashed)
    assert check(root, approved) == [
        (
            "uv.lock: requests 2.34.2 file https://files.pythonhosted.org/packages/ee/requests-2.34.2-cp312-none-any.whl "
            "has no recorded hash"
        )
    ]


def test_a_url_sourced_package_reads_its_files_from_the_source_url(tmp_path: Path) -> None:
    lock = UV_LOCK.replace(
        'source = { registry = "https://pypi.org/simple" }\n'
        'sdist = { url = "https://files.pythonhosted.org/packages/aa/requests-2.34.2.tar.gz", hash = "sha256:aaa" }\n'
        'wheels = [{ url = "https://files.pythonhosted.org/packages/bb/requests-2.34.2-py3-none-any.whl", hash = "sha256:bbb" }]',
        'source = { url = "https://files.pythonhosted.org/packages/aa/requests-2.34.2.tar.gz" }\n'
        'sdist = { hash = "sha256:aaa" }',
    )
    assert lock != UV_LOCK
    root = repo(tmp_path, lock, None)
    assert check(root, approved_for(root)) == []


def test_a_binary_bun_lockb_is_refused_with_the_way_out(tmp_path: Path) -> None:
    root = repo(tmp_path, bun=None)
    approved = approved_for(root)
    (root / "web").mkdir()
    (root / "web" / "bun.lockb").write_bytes(b"\x00\x01binary")
    assert check(root, approved) == [
        "web/bun.lockb: bun.lockb can't be checked; use the text bun.lock (bun install --save-text-lockfile)"
    ]
