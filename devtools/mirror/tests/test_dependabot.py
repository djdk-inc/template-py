from __future__ import annotations

import subprocess
from pathlib import Path

from mirror.pins import scan

GOOD = """version: 2
updates:
  - package-ecosystem: "uv"
    directory: "/"
    schedule:
      interval: "weekly"
    cooldown:
      default-days: 7
    groups:
      patch-and-minor:
        update-types: ["patch", "minor"]
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "weekly"
    cooldown:
      default-days: 7
"""


def repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


def whys(root: Path) -> list[str]:
    return [f"{h.path}:{h.line}: {h.why}" for h in scan(root)]


def test_a_config_with_a_seven_day_cooldown_on_every_ecosystem_passes(tmp_path: Path) -> None:
    root = repo(tmp_path, {"uv.lock": "", ".github/workflows/x.yml": "on: push\n", ".github/dependabot.yml": GOOD})
    assert whys(root) == []


def test_an_entry_without_the_cooldown_is_named_at_its_line(tmp_path: Path) -> None:
    text = GOOD.replace("    cooldown:\n      default-days: 7\n", "", 1)
    root = repo(tmp_path, {"uv.lock": "", ".github/dependabot.yml": text})
    assert [w.split(": ")[0] for w in whys(root)] == [".github/dependabot.yml:3"]


def test_a_cooldown_under_seven_days_is_a_hit(tmp_path: Path) -> None:
    root = repo(tmp_path, {"uv.lock": "", ".github/dependabot.yml": GOOD.replace("default-days: 7", "default-days: 3")})
    assert len(whys(root)) == 2


def test_an_ecosystem_the_repo_uses_without_an_entry_is_a_hit(tmp_path: Path) -> None:
    root = repo(
        tmp_path, {"uv.lock": "", "app/web/bun.lock": "", "Dockerfile": "FROM x", ".github/dependabot.yml": GOOD}
    )
    found = [w for w in whys(root) if w.startswith(".github/dependabot.yml")]
    assert len(found) == 2
    assert any("/app/web" in w for w in found)
    assert any("docker" in w for w in found)


def test_a_repo_with_a_lock_and_no_config_is_a_hit(tmp_path: Path) -> None:
    root = repo(tmp_path, {"uv.lock": ""})
    assert [w.split(": ")[0] for w in whys(root)] == [".github/dependabot.yml:1"]


def test_a_repo_with_nothing_to_update_needs_no_config(tmp_path: Path) -> None:
    root = repo(tmp_path, {"README.md": "hi\n"})
    assert whys(root) == []


def test_a_semver_cooldown_under_seven_days_is_a_hit(tmp_path: Path) -> None:
    for key in ("semver-major-days", "semver-minor-days", "semver-patch-days"):
        text = GOOD.replace("      default-days: 7\n", f"      default-days: 7\n      {key}: 3\n", 1)
        root = repo(tmp_path / key, {"uv.lock": "", ".github/dependabot.yml": text})
        found = whys(root)
        assert [w.split(": ")[0] for w in found] == [".github/dependabot.yml:3"], key
        assert key in found[0]
    longer = GOOD.replace("      default-days: 7\n", "      default-days: 7\n      semver-major-days: 30\n", 1)
    assert whys(repo(tmp_path / "longer", {"uv.lock": "", ".github/dependabot.yml": longer})) == []


def test_a_cooldown_exclude_list_is_a_hit(tmp_path: Path) -> None:
    text = GOOD.replace("      default-days: 7\n", '      default-days: 7\n      exclude: ["requests"]\n', 1)
    found = whys(repo(tmp_path, {"uv.lock": "", ".github/dependabot.yml": text}))
    assert [w.split(": ")[0] for w in found] == [".github/dependabot.yml:3"]
    assert "exclude" in found[0]


def test_switching_updates_off_is_a_hit(tmp_path: Path) -> None:
    ignored = GOOD.replace('    directory: "/"\n', '    directory: "/"\n    ignore:\n      - dependency-name: "*"\n', 1)
    found = whys(repo(tmp_path / "ignore", {"uv.lock": "", ".github/dependabot.yml": ignored}))
    assert [w.split(": ")[0] for w in found] == [".github/dependabot.yml:3"]
    assert "ignore" in found[0]
    closed = GOOD.replace('    directory: "/"\n', '    directory: "/"\n    open-pull-requests-limit: 0\n', 1)
    found = whys(repo(tmp_path / "closed", {"uv.lock": "", ".github/dependabot.yml": closed}))
    assert [w.split(": ")[0] for w in found] == [".github/dependabot.yml:3"]
    assert "open-pull-requests-limit" in found[0]
    one = GOOD.replace('    directory: "/"\n', '    directory: "/"\n    ignore:\n      - dependency-name: "boto3"\n', 1)
    assert whys(repo(tmp_path / "one", {"uv.lock": "", ".github/dependabot.yml": one})) == []


def test_a_dockerfile_named_in_any_case_needs_a_docker_entry(tmp_path: Path) -> None:
    for name in ("app.dockerfile", "dockerfile", "deploy/Web.Dockerfile", "containerfile.dev"):
        root = repo(tmp_path / name.replace("/", "_"), {"uv.lock": "", name: "FROM x", ".github/dependabot.yml": GOOD})
        assert any(w.startswith(".github/dependabot.yml") and "docker" in w for w in whys(root)), name
