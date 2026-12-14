"""preflight/setup.sh run as the environment runs it: in a folder of checkouts, with no network credentials needed."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from preflight import preflight

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "preflight" / "setup.sh"


def hermetic(tmp_path: Path, fake: Path) -> dict[str, str]:
    (fake / "curl").write_text("#!/bin/sh\nexit 7\n")
    (fake / "curl").chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{fake}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PREFLIGHT_DEVTOOLS": str(tmp_path / "devtools"),
        "PREFLIGHT_BIN": str(tmp_path / "linked"),
        "PREFLIGHT_STATE": str(tmp_path / "state"),
    }


def test_setup_never_fails_the_container_and_reports_each_checkout(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    (checkouts / "plain").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(checkouts / "plain")], check=True)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "preflight").write_text("#!/bin/sh\necho 'preflight: PASS, 1 checks green'\n")
    (fake / "preflight").chmod(0o755)
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    env = hermetic(tmp_path, fake)
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "preflight: 1 repo(s) green" in done.stdout


def test_setup_names_git_and_prints_each_red_line(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    (checkouts / "red").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(checkouts / "red")], check=True)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "preflight").write_text(
        "#!/bin/sh\necho 'preflight FAIL git-read djdk-inc/red: this session was not given djdk-inc/red'\n"
        "echo 'preflight: FAIL, 1 of 3 checks red'\n"
    )
    (fake / "preflight").chmod(0o755)
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    env = hermetic(tmp_path, fake)
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "git version" in done.stdout
    assert "preflight: 0 repo(s) green, 1 red" in done.stdout
    assert "red: preflight FAIL git-read djdk-inc/red" in done.stdout
    assert "gh " in done.stdout


def test_setup_leaves_the_machine_git_alone_when_nothing_new_can_be_installed(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    checkouts.mkdir()
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "preflight").write_text("#!/bin/sh\necho 'preflight: PASS, 1 checks green'\n")
    (fake / "preflight").chmod(0o755)
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    (tmp_path / "linked").mkdir()
    done = subprocess.run(
        ["bash", str(SCRIPT)], cwd=checkouts, env=hermetic(tmp_path, fake), capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "devtools").exists()
    assert list((tmp_path / "linked").iterdir()) == []


def test_a_planted_wrong_hash_installs_nothing_and_preflight_names_the_tool_red(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    checkouts.mkdir()
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "curl").write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && echo tampered > "$2"; shift; done\nexit 0\n'
    )
    (fake / "curl").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PREFLIGHT_DEVTOOLS": str(tmp_path / "devtools"),
        "PREFLIGHT_BIN": str(tmp_path / "linked"),
        "PREFLIGHT_STATE": str(tmp_path / "state"),
    }
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / ".local" / "bin" / "uv").exists()
    failures = tmp_path / "state" / "setup-failures"
    assert "uv" in failures.read_text().split()
    red = [r for r in preflight(tmp_path, {}, lambda a, c: (1, ""), lambda n: None, "linux", failures) if not r.ok]
    named = [r for r in red if r.check == "setup"]
    assert [r.target for r in named if r.target == "uv"] == ["uv"]
    assert all(r.required and "sha256" in r.detail for r in named)


def test_a_clean_setup_leaves_no_failure_for_preflight_to_name(tmp_path: Path) -> None:
    failures = tmp_path / "setup-failures"
    failures.write_text("")
    results = preflight(tmp_path, {}, lambda a, c: (1, ""), lambda n: None, "linux", failures)
    assert [r for r in results if r.check == "setup"] == []


def test_a_cloud_session_whose_setup_script_never_ran_is_told_the_command(tmp_path: Path) -> None:
    repo = tmp_path / "checkouts" / "plain"
    repo.mkdir(parents=True)
    missing = tmp_path / "state" / "setup-failures"
    results = preflight(repo, {}, lambda a, c: (1, ""), lambda n: None, "linux", missing, cloud=True)
    red = [r for r in results if r.check == "setup"]
    assert [r.target for r in red] == ["script"]
    assert not red[0].ok
    assert f"{tmp_path / 'checkouts'}/template-py/devtools/preflight/setup.sh" in red[0].detail


def test_off_the_cloud_a_missing_setup_record_is_not_a_problem(tmp_path: Path) -> None:
    missing = tmp_path / "state" / "setup-failures"
    results = preflight(tmp_path, {}, lambda a, c: (1, ""), lambda n: None, "darwin", missing, cloud=False)
    assert [r for r in results if r.check == "setup"] == []


def fake_template(checkouts: Path, marker: str) -> str:
    repo = checkouts / "template-py"
    dev = repo / "devtools"
    dev.mkdir(parents=True)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (dev / "pyproject.toml").write_text(
        '[project]\nname = "devtools"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = []\n\n'
        '[project.scripts]\nhello = "hello:main"\n'
    )
    (dev / "hello.py").write_text(f'def main() -> int:\n    print("{marker}")\n    return 0\n')
    subprocess.run(["uv", "lock", "--offline", "--quiet", "--project", str(dev)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", marker], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def pin(checkouts: Path, commit: str) -> None:
    dev = checkouts / "template-py" / "devtools"
    (dev / "preflight.toml").write_text(f'[devtools]\ncommit = "{commit}"\n')


def test_dev_tools_install_from_the_pinned_commit_never_the_head(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    pinned = fake_template(checkouts, "pinned")
    dev = checkouts / "template-py" / "devtools"
    git = ["git", "-C", str(dev.parent), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    (dev / "hello.py").write_text('def main() -> int:\n    print("head")\n    return 0\n')
    pin(checkouts, pinned)
    subprocess.run([*git, "commit", "-qam", "head"], check=True)
    (checkouts / "plain").mkdir()
    subprocess.run(["git", "init", "-q", str(checkouts / "plain")], check=True)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    env = {**hermetic(tmp_path, fake), "PREFLIGHT_DEVHOME": str(tmp_path / "devhome"), "UV_OFFLINE": "1"}
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    state = tmp_path / "state"
    assert (state / "setup-failures").read_text().split() == []
    assert (state / "devtools-commit").read_text().strip() == pinned
    hello = tmp_path / ".local" / "bin" / "hello"
    ran = subprocess.run([str(hello)], capture_output=True, text=True, check=True, env={"PATH": "/usr/bin:/bin"})
    assert ran.stdout.strip() == "pinned"
    failures = state / "setup-failures"
    plain = checkouts / "plain"
    results = preflight(plain, {}, lambda a, c: (1, ""), lambda n: None, "linux", failures, cloud=True)
    assert [r for r in results if r.check == "setup"] == []
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "newer"], check=True)
    newer = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    pin(checkouts, newer)
    results = preflight(plain, {}, lambda a, c: (1, ""), lambda n: None, "linux", failures, cloud=True)
    drift = [r for r in results if r.check == "setup"]
    assert [(r.target, r.ok) for r in drift] == [("devtools", False)]
    assert pinned[:12] in drift[0].detail and newer[:12] in drift[0].detail


def test_a_pin_that_cannot_install_is_named_red_and_the_container_still_starts(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    fake_template(checkouts, "pinned")
    pin(checkouts, "0" * 40)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    env = {**hermetic(tmp_path, fake), "PREFLIGHT_DEVHOME": str(tmp_path / "devhome"), "UV_OFFLINE": "1"}
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    failures = tmp_path / "state" / "setup-failures"
    assert failures.read_text().split() == ["devtools"]
    assert not (tmp_path / "state" / "devtools-commit").exists()
    assert not (tmp_path / ".local" / "bin" / "hello").exists()
    results = preflight(tmp_path, {}, lambda a, c: (1, ""), lambda n: None, "linux", failures)
    named = [r for r in results if r.check == "setup"]
    assert [r.target for r in named] == ["devtools"]
    assert "pinned commit" in named[0].detail


def test_the_dev_tools_pin_names_a_full_commit() -> None:
    import tomllib

    commit = tomllib.loads((REPO / "preflight.toml").read_text())["devtools"]["commit"]
    assert len(commit) == 40 and all(c in "0123456789abcdef" for c in commit)
