"""FR-32: end to end with real uv locks over a local index; only the advisory data is supplied."""

from __future__ import annotations

import base64
import hashlib
import subprocess
import tomllib
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import remedy
from mirror import Key

INDEX = {
    "lib-1.0.0": [],
    "lib-1.2.0": [],
    "lib-2.0.0": [],
    "tool-1.0.0": ["lib==1.0.0"],
    "nofix-1.0.0": [],
    "wrapper-1.0.0": ["nofix"],
    "plain-1.0.0": [],
}


def wheel(folder: Path, name: str, version: str, needs: Sequence[str]) -> None:
    info = f"{name}-{version}.dist-info"
    requires = "".join(f"Requires-Dist: {n}\n" for n in needs)
    files = {
        f"{name}/__init__.py": "",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(
        f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(body.encode()).digest()).decode().rstrip('=')},\n"
        for path, body in files.items()
    )
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as archive:
        for path, body in files.items():
            archive.writestr(path, body)
        archive.writestr(f"{info}/RECORD", record + f"{info}/RECORD,,\n")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def project(tmp_path: Path, needs: Sequence[str], files: dict[str, str] | None = None) -> Path:
    index = tmp_path / "index"
    index.mkdir()
    for spec, requires in INDEX.items():
        name, version = spec.split("-")
        wheel(index, name, version, requires)
    root = tmp_path / "project"
    root.mkdir()
    listed = ", ".join(f'"{n}"' for n in needs)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "app"\nversion = "0"\nrequires-python = ">=3.11"\ndependencies = []\n\n'
        f"[dependency-groups]\ndev = [{listed}]\n\n"
        f'[tool.uv]\npackage = false\nno-index = true\nfind-links = ["{index}"]\n'
    )
    for name, body in (files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body)
    (root / ".gitignore").write_text(".venv/\n")
    subprocess.run(["uv", "lock", "-q"], cwd=root, check=True)
    git(root, "init", "-q", "-b", "work")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "seed")
    return root


def sources(bad: dict[str, list[str]]) -> remedy.Sources:
    def advisories(keys: Sequence[Key]) -> dict[Key, list[str]]:
        return {k: ["GHSA-test"] if k[2] in bad.get(k[1], []) else [] for k in keys}

    def fixed(_: str, name: str, current: Sequence[str]) -> list[str]:
        versions = [s.split("-")[1] for s in INDEX if s.split("-")[0] == name]
        clean = [v for v in versions if v not in bad[name] and remedy.order(v) > max(map(remedy.order, current))]
        return sorted(clean, key=remedy.order, reverse=True)

    return remedy.Sources(advisories, fixed, lambda root, paths: [])


def versions(root: Path) -> dict[str, str]:
    return {k[1]: k[2] for k in remedy.locked(root / "uv.lock")}


def overrides(root: Path) -> list[str]:
    return tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"].get("override-dependencies", [])


def escalations(root: Path) -> list[dict[str, Any]]:
    return tomllib.loads((root / remedy.ESCALATIONS).read_text())["escalation"]


def test_a_flagged_package_moves_to_the_fixed_version_overriding_its_parents_pin(tmp_path: Path) -> None:
    root = project(tmp_path, ["tool"])
    outcome = remedy.in_place(root, sources({"lib": ["1.0.0"]}))
    assert outcome.problems == []
    assert versions(root) == {"tool": "1.0.0", "lib": "2.0.0"}
    assert overrides(root) == ["lib>=2.0.0,<3"]
    assert git(root, "status", "--porcelain") == ""
    assert git(root, "rev-list", "--count", "HEAD") == "2"


def test_a_direct_exact_pin_is_rewritten_within_its_major_without_an_override(tmp_path: Path) -> None:
    root = project(tmp_path, ["lib==1.0.0"])

    def fixed(_: str, name: str, current: Sequence[str]) -> list[str]:
        return ["1.2.0", "2.0.0"]

    given = sources({"lib": ["1.0.0"]})
    assert remedy.in_place(root, remedy.Sources(given.advisories, fixed, given.approve)).problems == []
    assert versions(root) == {"lib": "1.2.0"}
    assert overrides(root) == []


def test_with_no_fix_the_tool_that_pulls_it_in_is_removed_and_escalated(tmp_path: Path) -> None:
    root = project(tmp_path, ["wrapper", "plain"])
    outcome = remedy.in_place(root, sources({"nofix": ["1.0.0"]}))
    assert outcome.problems == []
    assert versions(root) == {"plain": "1.0.0"}
    [record] = escalations(root)
    assert (record["package"], record["removed"], record["advisories"]) == ("nofix", ["wrapper"], ["GHSA-test"])
    assert git(root, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("path", "body", "replaced"),
    [
        ("scripts/check.py", "import wrapper\n", "import plain\n"),
        ("baseline.toml", 'lint = "wrapper"\n', 'lint = "plain"\n'),
    ],
)
def test_removing_a_tool_the_gate_needs_stays_red_until_a_replacement_exists(
    tmp_path: Path, path: str, body: str, replaced: str
) -> None:
    root = project(tmp_path, ["wrapper", "plain"], {path: body})
    given = sources({"nofix": ["1.0.0"]})
    assert remedy.in_place(root, given).problems
    assert remedy.in_place(root, given).problems
    (root / path).write_text(replaced)
    assert remedy.in_place(root, given).problems == []


def test_a_clean_lock_is_left_alone(tmp_path: Path) -> None:
    root = project(tmp_path, ["tool"])
    head = git(root, "rev-parse", "HEAD")
    assert remedy.in_place(root, sources({})) == remedy.Outcome()
    assert (git(root, "rev-parse", "HEAD"), git(root, "status", "--porcelain")) == (head, "")


def test_someones_uncommitted_manifest_is_fixed_but_not_committed(tmp_path: Path) -> None:
    root = project(tmp_path, ["tool"])
    manifest = root / "pyproject.toml"
    manifest.write_text(manifest.read_text().replace('version = "0"', 'version = "1"'))
    subprocess.run(["uv", "lock", "-q"], cwd=root, check=True)
    head = git(root, "rev-parse", "HEAD")
    remedy.in_place(root, sources({"lib": ["1.0.0"]}))
    assert versions(root)["lib"] == "2.0.0"
    assert git(root, "rev-parse", "HEAD") == head


def test_there_is_no_argument_that_accepts_an_advisory() -> None:
    assert remedy.main(["--ignore", "GHSA-test"]) == 2
