import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

from scripts.gate import SETUP, full_plan

ROOT = Path(__file__).resolve().parent.parent.parent


WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def test_every_workflow_is_disabled() -> None:
    assert WORKFLOWS, "no workflow files to check"
    for workflow in WORKFLOWS:
        text = workflow.read_text(encoding="utf-8")
        assert re.search(r"^on:\s*\n  workflow_dispatch:\s*\n(?!  )", text, flags=re.MULTILINE), workflow.name
        jobs = re.findall(r"^  ([A-Za-z0-9_-]+):\n((?:    .*\n|\s*\n)*)", text.split("\njobs:\n", 1)[1], re.MULTILINE)
        assert jobs, f"{workflow.name}: no jobs"
        assert all(re.match(r"    if: false\n", body) for _, body in jobs), f"{workflow.name}: a job can run"


def pre_push_jobs() -> list[dict[str, object]]:
    data = tomllib.loads((ROOT / "lefthook.toml").read_text(encoding="utf-8"))
    return list(data["pre-push"]["jobs"])


def test_the_pre_push_hook_is_the_gate(tmp_path: Path) -> None:
    gate = next(job for job in pre_push_jobs() if str(job["run"]).endswith("scripts/pre-push"))
    assert gate["use_stdin"] is True
    assert str(gate["run"]).startswith("unset $(git rev-parse --local-env-vars);")
    record = tmp_path / "uv-args"
    (tmp_path / "uv").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {record}\n')
    (tmp_path / "uv").chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    subprocess.run(["bash", "scripts/gate", "--extra"], cwd=ROOT, env=env, input="", text=True, check=True)
    assert record.read_text().split() == [
        "run",
        "--frozen",
        "--quiet",
        "python",
        "scripts/gate.py",
        "--pre-push",
        "--extra",
    ]


TRUNK = "trunk"


def wrapper_repo(tmp_path: Path, gate_exit: int, remote_head: bool = True) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "pre-push", repo / "scripts" / "pre-push")
    stub = f'#!/bin/sh\ncat >/dev/null\ntouch "$(git rev-parse --git-common-dir)/gate-ran"\nexit {gate_exit}\n'
    (repo / "scripts" / "gate").write_text(stub, encoding="utf-8")
    (repo / "scripts" / "gate").chmod(0o755)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout
    if remote_head:
        subprocess.run(["git", "update-ref", f"refs/remotes/origin/{TRUNK}", "HEAD"], cwd=repo, check=True)
        subprocess.run(
            ["git", "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{TRUNK}"], cwd=repo, check=True
        )
    return repo, head.strip()


def push(repo: Path, stdin: str) -> int:
    return subprocess.run(["bash", "scripts/pre-push"], cwd=repo, input=stdin, text=True, check=False).returncode


def test_a_green_push_of_a_clean_head_writes_the_land_gate_record(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 0)
    assert push(repo, f"refs/heads/x {head} refs/heads/x {'0' * 40}\n") == 0
    assert (repo / ".git" / "land" / "gate" / head).is_file()


def test_a_red_push_fails_and_writes_no_record(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 1)
    assert push(repo, f"refs/heads/x {head} refs/heads/x {'0' * 40}\n") == 1
    assert not (repo / ".git" / "land" / "gate").exists()


def test_the_gate_record_names_the_branch_pushed_to(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 0)
    assert push(repo, f"HEAD {head} refs/heads/work/x {'0' * 40}\n") == 0
    assert (repo / ".git" / "land" / "gate" / head).read_text().split()[1] == "work/x"


def test_the_trunk_moves_only_from_the_land_tree(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 0)
    common = repo / ".git"
    to_main = f"refs/heads/x {head} refs/heads/{TRUNK} {'0' * 40}\n"
    assert push(repo, to_main) == 1
    assert push(repo, f"(delete) {'0' * 40} refs/heads/{TRUNK} {head}\n") == 1
    assert not (common / "gate-ran").exists()
    assert not (common / "land" / "gate").exists()
    tree = common / "land" / "tree"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(tree)], cwd=repo, check=True)
    assert push(tree, to_main) == 0
    assert (common / "gate-ran").is_file()
    assert (common / "land" / "gate" / head).read_text().split()[1] == TRUNK


def test_a_push_with_no_remote_head_is_refused_before_the_gate(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 0, remote_head=False)
    assert push(repo, f"refs/heads/x {head} refs/heads/x {'0' * 40}\n") == 1
    assert not (repo / ".git" / "gate-ran").exists()


def test_a_push_of_only_deletes_or_tags_is_not_gated(tmp_path: Path) -> None:
    repo, head = wrapper_repo(tmp_path, 1)
    stdin = f"(delete) {'0' * 40} refs/heads/x {head}\nrefs/tags/v1 {head} refs/tags/v1 {'0' * 40}\n"
    assert push(repo, stdin) == 0


def test_the_full_gate_runs_every_check() -> None:
    commands = " ".join(" ".join(step.cmd) for step in (*SETUP, *full_plan(()).steps))
    tools = {"sync --locked", "scripts/setup.py", "lock --check", "gitleaks", "scripts/audit.py"}
    tools |= {"ruff check", "ruff format --check", "pyright", "ast-grep scan", "pytest", "evals/run.py"}
    assert {tool for tool in tools if tool not in commands} == set()
