import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import gate

ROOT = Path(__file__).resolve().parent.parent.parent
ZERO = "0" * 40
FR = "FR-2"
COMMENTS = (
    f"{FR}: A comment in a Python, Bash, YAML or TOML file is rejected by the repo's checkers, and a shebang is not."
)
DIRECTIVES = (
    f"{FR}: Every directive through `directives_through` in `enforcement.toml` names checks that exist in the tree, "
    "or gives a prose reason."
)
PUSH = f"{FR}: A push runs the gate through the pre-push hook, and a red gate refuses the push."
MAIN = f"{FR}: A push straight to main is refused before it leaves the machine."
TOOLCHAIN = (
    f"{FR}: The full gate runs ruff lint and format, ast-grep, pyright, pytest and gitleaks, and every Python tool "
    "in it runs through uv, held to uv.lock."
)
ACCEPTANCE = (COMMENTS, DIRECTIVES, PUSH, MAIN, TOOLCHAIN)


def named(line: str) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("acceptance", [line], ids=[line])


def run(args: list[str], stdin: str = "", env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, input=stdin, capture_output=True, text=True, env=env, check=False)


def test_every_fr_2_acceptance_line_in_product_md_has_a_test() -> None:
    product = (ROOT / "PRODUCT.md").read_text(encoding="utf-8")
    found = re.search(rf"^### {FR}:.*?(?=^#{{1,4}} |\Z)", product, flags=re.MULTILINE | re.DOTALL)
    assert found is not None
    lines = re.findall(r"^  - (.+)$", found.group(0).split("**Acceptance:**", 1)[1], flags=re.MULTILINE)
    assert sorted(f"{FR}: {line}" for line in lines) == sorted(ACCEPTANCE)


def scan(path: Path) -> int:
    if path.suffix == ".toml":
        return run([*gate.UV, "python", "scripts/check.py", str(path)]).returncode
    return run([*gate.UV, "ast-grep", "scan", "--no-ignore", "vcs", str(path)]).returncode


@named(COMMENTS)
@pytest.mark.parametrize(
    ("name", "commented", "clean"),
    [
        ("a.py", "x = 1  # note\n", "#!/usr/bin/env python3\nx = 1\n"),
        ("a.sh", "#!/usr/bin/env bash\necho hi # note\n", "#!/usr/bin/env bash\necho hi\n"),
        ("a.yml", "a: 1 # note\n", "a: 1\n"),
        ("a.toml", "a = 1 # note\n", "a = 1\n"),
    ],
    ids=["python", "bash", "yaml", "toml"],
)
def test_comments_are_rejected(tmp_path: Path, acceptance: str, name: str, commented: str, clean: str) -> None:
    bad = tmp_path / "bad" / name
    good = tmp_path / "good" / name
    for path, text in ((bad, commented), (good, clean)):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    assert (scan(bad), scan(good)) == (1, 0)


@named(DIRECTIVES)
def test_every_directive_is_checked_or_reasoned(acceptance: str) -> None:
    data = tomllib.loads((ROOT / "enforcement.toml").read_text(encoding="utf-8"))
    tracked = set(run(["git", "ls-files"]).stdout.splitlines())
    directives = data["directive"]
    assert sorted(int(number) for number in directives) == list(range(1, data["directives_through"] + 1))
    for number, entry in directives.items():
        checks = entry.get("enforced_by", [])
        reason = entry.get("prose_reason", "").strip()
        assert bool(checks) != bool(reason), f"directive {number} needs checks or a prose reason, not both"
        assert [check for check in checks if check not in tracked] == [], f"directive {number}"


def fake_uv(tmp_path: Path, code: int) -> dict[str, str]:
    bin_dir = tmp_path / f"bin-{code}"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(f"#!/bin/sh\nexit {code}\n", encoding="utf-8")
    uv.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


@named(PUSH)
def test_a_red_gate_refuses_the_push(tmp_path: Path, acceptance: str) -> None:
    hook = Path(run(["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push"]).stdout.strip())
    assert hook.is_file() and os.access(hook, os.X_OK)
    assert "lefthook" in hook.read_text(encoding="utf-8")
    jobs = tomllib.loads((ROOT / "lefthook.toml").read_text(encoding="utf-8"))["pre-push"]["jobs"]
    assert [job["run"].split("; ")[-1] for job in jobs] == ["scripts/pre-push"]
    parent = run(["git", "rev-parse", "HEAD~1"]).stdout.strip()
    pushed = f"refs/heads/work/fr-2 {parent} refs/heads/work/fr-2 {ZERO}\n"
    red = run(["scripts/pre-push", "origin", "url"], pushed, fake_uv(tmp_path, 1)).returncode
    green = run(["scripts/pre-push", "origin", "url"], pushed, fake_uv(tmp_path, 0)).returncode
    assert (red != 0, green) == (True, 0)


@named(MAIN)
def test_a_push_to_main_is_refused(tmp_path: Path, acceptance: str) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "pre-push", repo / "scripts" / "pre-push")
    gate_stub = repo / "scripts" / "gate"
    gate_stub.write_text('#!/bin/sh\ncat >/dev/null\ntouch "$(git rev-parse --git-common-dir)/gate-ran"\n')
    gate_stub.chmod(0o755)
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
        ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    ran = repo / ".git" / "gate-ran"
    seen: list[tuple[int, bool]] = []
    for local, sha, remote_ref in (
        ("refs/heads/main", head, "refs/heads/main"),
        ("HEAD", head, "refs/heads/main"),
        ("(delete)", ZERO, "refs/heads/main"),
        ("HEAD", head, "refs/heads/work/fr-2"),
    ):
        stdin = f"{local} {sha} {remote_ref} {ZERO}\n"
        code = subprocess.run(
            ["bash", "scripts/pre-push", "origin", "url"], cwd=repo, input=stdin, text=True
        ).returncode
        seen.append((code, ran.exists()))
        ran.unlink(missing_ok=True)
    assert seen == [(1, False), (1, False), (1, False), (0, True)]


@named(TOOLCHAIN)
def test_the_full_gate_runs_the_toolchain_frozen(acceptance: str) -> None:
    steps = {step.name: step.cmd for step in gate.full_plan(()).steps}
    frozen = gate.UV
    assert frozen[2] in ("--frozen", "--locked")
    assert steps["lint"][:5] == (*frozen, "ruff", "check")
    assert steps["format"][:6] == (*frozen, "ruff", "format", "--check")
    assert steps["ast-grep"][:5] == (*frozen, "ast-grep", "scan")
    assert steps["pyright"] == (*frozen, "pyright")
    assert steps["tests"][:4] == (*frozen, "pytest")
    assert steps["gitleaks"][0] == ".venv/bin/gitleaks"
    runs = [cmd for cmd in steps.values() if cmd[0] == "uv" and cmd[1] == "run"]
    assert runs and all(cmd[:3] == frozen for cmd in runs)
