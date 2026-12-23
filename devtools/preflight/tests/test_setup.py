"""preflight/setup.sh run as the environment runs it: in a folder of checkouts, with no network credentials needed."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

from preflight import preflight

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "setup.sh"
PIN = re.compile(r"^(\S+) (\S+) (\S+) ([0-9a-f]{64})$", re.MULTILINE)


def hermetic(tmp_path: Path, fake: Path) -> dict[str, str]:
    (fake / "curl").write_text("#!/bin/sh\nexit 7\n")
    (fake / "curl").chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{fake}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "PREFLIGHT_DEVTOOLS": str(tmp_path / "devtools"),
        "PREFLIGHT_BIN": str(tmp_path / "linked"),
        "PREFLIGHT_STATE": str(tmp_path / "state"),
        "PREFLIGHT_DEVTOOLS_SOURCE": f"file://{tmp_path}/no-such-source",
        "PREFLIGHT_PYTHON_INDEX": f"file://{tmp_path}/no-such-index",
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
        "TMPDIR": str(tmp_path),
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
    assert "artifactregistry.googleapis.com" in red[0].detail


def test_off_the_cloud_a_missing_setup_record_is_not_a_problem(tmp_path: Path) -> None:
    missing = tmp_path / "state" / "setup-failures"
    results = preflight(tmp_path, {}, lambda a, c: (1, ""), lambda n: None, "darwin", missing, cloud=False)
    assert [r for r in results if r.check == "setup"] == []


REGISTRY = "https://registry.example.invalid/files"
FETCH = (
    '#!/bin/sh\nout=; url=\nwhile [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift;; http*) url=$1;; esac; shift; done\n'
    'echo "$url" >> "$FETCH_LOG"\nname=${url#"$REGISTRY"/}; name=${name%:download*}\n'
    'pkg=${name%%:*}; file=${name##*:}\ncp "$FIXTURES/$pkg/$file" "$out"\n'
)


def wheel(folder: Path, name: str, marker: str) -> tuple[str, str]:
    file = f"{name}-0.2.0-py3-none-any.whl"
    info = f"{name}-0.2.0.dist-info"
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.2.0\n"
    body = f'def main() -> int:\n    print("{marker}")\n    return 0\n'
    entries = {
        f"{name}.py": body,
        f"{info}/METADATA": meta,
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": f"[console_scripts]\n{name}hello = {name}:main\n",
        f"{info}/RECORD": "",
    }
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / file, "w") as archive:
        for path, text in entries.items():
            archive.writestr(path, text)
    return file, hashlib.sha256((folder / file).read_bytes()).hexdigest()


def registry_run(tmp_path: Path, main_reachable: bool = True) -> subprocess.CompletedProcess[str]:
    fixtures = tmp_path / "fixtures"
    pins: list[str] = []
    pyyaml, digest = wheel(fixtures / "pyyaml", "pyyaml", "pyyaml")
    pins.append(f"pyyaml 0.2.0 {pyyaml} {digest}")
    file, _ = wheel(fixtures / "devtools", "devtools", "published")
    (fixtures / "devtools" / "latest.txt").write_text(file)
    main_file, _ = wheel(fixtures / "main", "devtools", "main")
    source = fixtures / "main" / main_file if main_reachable else fixtures / "unreachable" / main_file
    (fixtures / "secrets").mkdir()
    (fixtures / "secrets" / "secrets").write_text("#!/bin/sh\necho secrets-fixture\n")
    digest = hashlib.sha256((fixtures / "secrets" / "secrets").read_bytes()).hexdigest()
    pins.append(f"secrets 0.1.0 secrets {digest}")
    text = SCRIPT.read_text()
    block = PIN.findall(text)
    first = text.index("\n".join(" ".join(b) for b in block[:1]))
    last = text.index("PINS\n)", first)
    script = tmp_path / "setup.sh"
    script.write_text(text[:first] + "\n".join(pins) + "\n" + text[last:])
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    (tmp_path / "checkouts").mkdir()
    env = {
        **hermetic(tmp_path, fake),
        "PREFLIGHT_REGISTRY": REGISTRY,
        "PREFLIGHT_DEVTOOLS_SOURCE": source.as_uri(),
        "REGISTRY": REGISTRY,
        "FIXTURES": str(fixtures),
        "FETCH_LOG": str(tmp_path / "fetched"),
        "PREFLIGHT_DEVHOME": str(tmp_path / "devhome"),
        "UV_OFFLINE": "1",
    }
    (fake / "curl").write_text(FETCH)
    return subprocess.run(
        ["bash", str(script)], cwd=tmp_path / "checkouts", env=env, capture_output=True, text=True, check=False
    )


def ran_devtools(tmp_path: Path) -> str:
    command = str(tmp_path / ".local" / "bin" / "devtoolshello")
    return subprocess.run([command], capture_output=True, text=True, check=True, env={}).stdout.strip()


def test_devtools_install_from_main_with_no_pin_and_no_template_py_checkout(tmp_path: Path) -> None:
    (tmp_path / "fetched").write_text("")
    done = registry_run(tmp_path)
    assert done.returncode == 0, done.stderr
    state = tmp_path / "state"
    assert (state / "setup-failures").read_text().split() == []
    assert (state / "devtools-version").read_text().strip() == "0.2.0"
    assert ran_devtools(tmp_path) == "main"
    fetched = (tmp_path / "fetched").read_text().split()
    assert [url.split("/files/")[1].split(":")[0] for url in fetched] == ["secrets", "pyyaml"]
    installed = subprocess.run([str(tmp_path / "linked" / "secrets")], capture_output=True, text=True, check=True)
    assert installed.stdout.strip() == "secrets-fixture"
    assert not (tmp_path / "checkouts" / "template-py").exists()


def test_an_unreachable_main_installs_the_published_wheel_and_is_named_red(tmp_path: Path) -> None:
    (tmp_path / "fetched").write_text("")
    done = registry_run(tmp_path, main_reachable=False)
    assert done.returncode == 0, done.stderr
    assert ran_devtools(tmp_path) == "published"
    assert (tmp_path / "state" / "setup-failures").read_text().split() == ["devtools-not-from-main"]


def test_the_pins_cover_uv_git_gh_but_not_devtools_and_the_only_hosts_are_known() -> None:
    text = SCRIPT.read_text()
    pinned = {pkg for pkg, _, _, _ in PIN.findall(text)}
    assert pinned >= {"uv", "git", "gh", "secrets"} and "devtools" not in pinned
    hosts = set(re.findall(r"https?://([^/\s\"']+)", text))
    assert hosts == {"artifactregistry.googleapis.com", "us-west1-python.pkg.dev", "github.com"}


def test_every_devtools_dependency_has_a_pin() -> None:
    needed = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["dependencies"]
    pinned = {pkg for pkg, _, _, _ in PIN.findall(SCRIPT.read_text())}
    assert {re.split(r"[<>=!~ \[]", line)[0] for line in needed} <= pinned


def git_out(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def test_fr_branch_is_made_from_main_pushed_then_reused_and_main_never_moves(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    git_out("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "seed", cwd=seed)
    git_out("push", "-q", str(origin), "main", cwd=seed)
    main_before = git_out("rev-parse", "main", cwd=seed)
    checkouts = tmp_path / "checkouts"
    checkouts.mkdir()
    subprocess.run(["git", "clone", "-q", str(origin), str(checkouts / "repo")], check=True)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    branch = "work/fr-28-session-setup"
    env = {**hermetic(tmp_path, fake), "FR_BRANCH": branch}
    for _ in range(2):
        done = subprocess.run(
            ["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr
        assert git_out("rev-parse", "--abbrev-ref", "HEAD", cwd=checkouts / "repo") == branch
        heads = git_out(
            "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads", cwd=origin
        ).splitlines()
        assert heads == sorted([f"main {main_before}", f"{branch} {main_before}"])
    assert git_out("branch", "--format=%(refname:short)", cwd=checkouts / "repo").splitlines() == ["main", branch]
    state = tmp_path / "state" / "setup-failures"
    assert "fr-branch" not in state.read_text().split()


def test_a_branch_name_that_is_not_an_fr_branch_creates_nothing_and_is_recorded(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    git_out("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "seed", cwd=seed)
    git_out("push", "-q", str(origin), "main", cwd=seed)
    checkouts = tmp_path / "checkouts"
    checkouts.mkdir()
    subprocess.run(["git", "clone", "-q", str(origin), str(checkouts / "repo")], check=True)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").symlink_to(shutil.which("uv") or "/bin/true")
    env = {**hermetic(tmp_path, fake), "FR_BRANCH": "main; rm -rf x"}
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert git_out("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=origin) == "main"
    assert "fr-branch" in (tmp_path / "state" / "setup-failures").read_text().split()


def test_a_checkout_on_baseline_is_set_up_and_checked_and_one_that_fails_is_named_red(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    for name in ("good", "bad"):
        (checkouts / name).mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(checkouts / name)], check=True)
        (checkouts / name / "baseline.toml").write_text("[project]\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").write_text("#!/bin/sh\ncase \"$*\" in *'tool install'*baseline*) exit 0;; esac\nexit 0\n")
    (fake / "uv").chmod(0o755)
    (fake / "baseline").write_text(
        '#!/bin/sh\n[ "$1" = setup ] && exit 0\n[ "$(basename "$PWD")" = bad ] && exit 1\nexit 0\n'
    )
    (fake / "baseline").chmod(0o755)
    (fake / "preflight").write_text("#!/bin/sh\necho 'preflight: PASS, 1 checks green'\n")
    (fake / "preflight").chmod(0o755)
    env = hermetic(tmp_path, fake)
    done = subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "baseline: 1 repo(s) ready, 1 red" in done.stdout
    assert "baseline-bad" in (tmp_path / "state" / "setup-failures").read_text().split()


def test_a_baseline_that_cannot_be_installed_is_named_red(tmp_path: Path) -> None:
    checkouts = tmp_path / "checkouts"
    (checkouts / "r").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(checkouts / "r")], check=True)
    (checkouts / "r" / "baseline.toml").write_text("[project]\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uv").write_text("#!/bin/sh\nexit 1\n")
    (fake / "uv").chmod(0o755)
    (fake / "preflight").write_text("#!/bin/sh\necho 'preflight: PASS, 1 checks green'\n")
    (fake / "preflight").chmod(0o755)
    env = hermetic(tmp_path, fake)
    subprocess.run(["bash", str(SCRIPT)], cwd=checkouts, env=env, capture_output=True, text=True, check=False)
    assert "baseline" in (tmp_path / "state" / "setup-failures").read_text().split()
