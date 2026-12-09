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
ACCEPTANCE = {
    "comments": "FR-2: A comment in a Python, Bash, YAML or TOML file is rejected by the repo's checkers, "
    "and a shebang is not.",
    "directives": "FR-2: Every directive through `directives_through` in `enforcement.toml` names checks that exist "
    "in the tree, or gives a prose reason.",
    "push": "FR-2: A push runs the gate through the pre-push hook, and a red gate refuses the push.",
    "main": "FR-2: A push straight to main is refused before it leaves the machine.",
    "toolchain": "FR-2: The full gate runs ruff lint and format, ast-grep, pyright, pytest and gitleaks, and every "
    "Python tool in it runs through `uv run --frozen`.",
}


def run(args: list[str], stdin: str = "", env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, input=stdin, capture_output=True, text=True, env=env, check=False)


def fr_block(product: str, fr: str) -> str:
    found = re.search(rf"^### {fr}:.*?(?=^#{{1,4}} |\Z)", product, flags=re.MULTILINE | re.DOTALL)
    assert found is not None, f"{fr} is not in PRODUCT.md"
    return found.group(0)


def test_fr_2_names_every_acceptance_line_in_product_md() -> None:
    block = fr_block((ROOT / "PRODUCT.md").read_text(encoding="utf-8"), "FR-2")
    lines = re.findall(r"^  - (.+)$", block.split("**Acceptance:**", 1)[1], flags=re.MULTILINE)
    assert sorted(f"FR-2: {line}" for line in lines) == sorted(ACCEPTANCE.values())


def scan(path: Path) -> int:
    if path.suffix == ".toml":
        return run([*gate.UV, "python", "scripts/check.py", str(path)]).returncode
    return run([*gate.UV, "ast-grep", "scan", "--no-ignore", "vcs", str(path)]).returncode


@pytest.mark.parametrize(
    ("name", "commented", "clean"),
    [
        ("a.py", "x = 1  # note\n", "#!/usr/bin/env python3\nx = 1\n"),
        ("a.sh", "#!/usr/bin/env bash\necho hi # note\n", "#!/usr/bin/env bash\necho hi\n"),
        ("a.yml", "a: 1 # note\n", "a: 1\n"),
        ("a.toml", "a = 1 # note\n", "a = 1\n"),
    ],
)
def test_fr_2_comments(tmp_path: Path, name: str, commented: str, clean: str) -> None:
    assert "comments" in ACCEPTANCE
    bad = tmp_path / "bad" / name
    good = tmp_path / "good" / name
    for path, text in ((bad, commented), (good, clean)):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    assert (scan(bad), scan(good)) == (1, 0)


def test_fr_2_directives() -> None:
    assert "directives" in ACCEPTANCE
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


def test_fr_2_push(tmp_path: Path) -> None:
    assert "push" in ACCEPTANCE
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


def test_fr_2_main(tmp_path: Path) -> None:
    assert "main" in ACCEPTANCE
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


def test_fr_2_toolchain() -> None:
    assert "toolchain" in ACCEPTANCE
    steps = {step.name: step.cmd for step in gate.full_plan(()).steps}
    frozen = ("uv", "run", "--frozen")
    assert steps["lint"][:5] == (*frozen, "ruff", "check")
    assert steps["format"][:6] == (*frozen, "ruff", "format", "--check")
    assert steps["ast-grep"][:5] == (*frozen, "ast-grep", "scan")
    assert steps["pyright"] == (*frozen, "pyright")
    assert steps["tests"][:4] == (*frozen, "pytest")
    assert steps["gitleaks"][0] == ".venv/bin/gitleaks"
    runs = [cmd for cmd in steps.values() if cmd[0] == "uv" and cmd[1] == "run"]
    assert runs and all(cmd[:3] == frozen for cmd in runs)
