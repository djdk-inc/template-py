import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent.parent
HOOKS = ROOT / "scripts" / "hooks"


def hook(name: str, event: Mapping[str, object], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOKS / name)],
        input=json.dumps(event),
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def decision(result: subprocess.CompletedProcess[str]) -> str | None:
    if not result.stdout.strip():
        return None
    output = cast(dict[str, Any], json.loads(result.stdout))
    specific = cast(dict[str, Any], output.get("hookSpecificOutput", {}))
    return cast(str | None, specific.get("permissionDecision", output.get("decision")))


def denied(command: str) -> bool:
    result = hook("guard.py", {"tool_name": "Bash", "tool_input": {"command": command}})
    assert result.returncode == 0, result.stderr
    return decision(result) == "deny"


def test_guard_denies_bypassing_the_gate() -> None:
    assert denied("git commit --no-verify -m x")
    assert denied("git commit -nm x")
    assert denied("git push --no-verify origin work/x")
    assert denied("git push --force origin main")
    assert denied("git config core.hooksPath /dev/null")
    assert denied("git -c core.hookspath=/dev/null push origin work/x")
    assert denied("LEFTHOOK=0 git commit -m x")
    assert denied("git push --force origin work/x")
    assert denied("git push --force-with-lease origin work/x")
    assert denied("git push -f origin work/x")
    assert denied("git push origin +work/x")
    assert denied("gh repo delete djdk-inc/x --yes")
    assert denied("cp scripts/gate.py scripts/gate.py.bak")
    assert denied("tar czf backups/today.tgz src")


def test_guard_allows_ordinary_work() -> None:
    assert not denied("git status")
    assert not denied("git commit -m 'note the main idea'")
    assert not denied("git push -u origin work/main-menu")
    assert not denied("uv run --frozen python scripts/gate.py --full")
    assert not denied("land work/a work/b")
    assert not denied("git push -u origin HEAD")


def init_repo(path: Path, branch: str) -> None:
    for args in (["init", "-q", "-b", branch], ["commit", "-q", "--allow-empty", "-m", "start"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=path, check=True)


def test_guard_denies_edits_on_main_and_to_frozen_checkers(tmp_path: Path) -> None:
    on_main = tmp_path / "on-main"
    on_main.mkdir()
    init_repo(on_main, "main")
    edit = {"tool_name": "Edit", "tool_input": {"file_path": str(on_main / "a.py")}}
    assert decision(hook("guard.py", edit)) == "deny"
    on_work = tmp_path / "on-work"
    on_work.mkdir()
    init_repo(on_work, "work/x")
    edit = {"tool_name": "Write", "tool_input": {"file_path": str(on_work / "new" / "b.py")}}
    assert decision(hook("guard.py", edit)) is None
    goal = tmp_path / "goal"
    goal.mkdir()
    (goal / "check.py").write_text("")
    edit = {"tool_name": "Edit", "tool_input": {"file_path": str(goal / "check.py")}}
    assert decision(hook("guard.py", edit)) is None
    (goal / "check.py.sha256").write_text("x  check.py\n")
    assert decision(hook("guard.py", edit)) == "deny"
    for backup in ("a.py.bak", "a.py.orig", "backups/a.py"):
        edit = {"tool_name": "Write", "tool_input": {"file_path": str(on_work / backup)}}
        assert decision(hook("guard.py", edit)) == "deny", backup


def test_stop_gate_lets_a_clean_tree_stop(tmp_path: Path) -> None:
    init_repo(tmp_path, "work/x")
    result = hook("stop_gate.py", {"stop_hook_active": False, "cwd": str(tmp_path)}, cwd=tmp_path)
    assert (result.returncode, decision(result)) == (0, None)


def test_stop_gate_blocks_on_a_tampered_goal(tmp_path: Path) -> None:
    init_repo(tmp_path, "work/x")
    goal = tmp_path / "goal-dir"
    goal.mkdir()
    source = "print('ok')\n"
    (goal / "check.py").write_text(source)
    (tmp_path / ".git" / "info" / "exclude").write_text("goal-dir/\nwork/\n")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "goal").write_text(str(goal))
    event = {"stop_hook_active": False, "cwd": str(tmp_path)}
    (goal / "check.py.sha256").write_text(hashlib.sha256(source.encode()).hexdigest() + "  check.py\n")
    assert decision(hook("stop_gate.py", event, cwd=tmp_path)) is None
    (goal / "check.py.sha256").write_text("0" * 64 + "  check.py\n")
    assert decision(hook("stop_gate.py", event, cwd=tmp_path)) == "block"


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def test_tests_ignore_the_git_environment_of_the_hook_running_them(tmp_path: Path) -> None:
    pushed = tmp_path / "pushed"
    pushed.mkdir()
    init_repo(pushed, "trunk")
    linked = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "work/pushed", str(linked)], cwd=pushed, check=True)
    head = git_out(linked, "rev-parse", "HEAD")
    hook_env = {
        **os.environ,
        "GIT_DIR": git_out(linked, "rev-parse", "--absolute-git-dir"),
        "GIT_WORK_TREE": str(linked),
        "GIT_INDEX_FILE": git_out(linked, "rev-parse", "--path-format=absolute", "--git-path", "index"),
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"{Path(__file__).relative_to(ROOT)}::test_stop_gate_lets_a_clean_tree_stop",
            f"{Path(__file__).relative_to(ROOT)}::test_stop_gate_blocks_on_a_tampered_goal",
        ],
        cwd=ROOT,
        env=hook_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-2000:]
    assert git_out(linked, "rev-parse", "HEAD") == head
    assert git_out(pushed, "config", "--bool", "core.bare") == "false"


def test_after_edit_reports_a_comment(tmp_path: Path) -> None:
    target = ROOT / "work" / "after-edit-probe.py"
    target.parent.mkdir(exist_ok=True)
    event = {"tool_name": "Write", "tool_input": {"file_path": str(target)}}
    try:
        target.write_text("VALUE = 1\n")
        clean = hook("after_edit.py", event)
        target.write_text("# a comment\nVALUE = 1\n")
        commented = hook("after_edit.py", event)
    finally:
        target.unlink()
    assert (decision(clean), decision(commented)) == (None, "block")


def all_settings_commands() -> list[str]:
    settings = cast(dict[str, Any], json.loads((ROOT / ".claude" / "settings.json").read_text()))
    groups = cast(dict[str, list[dict[str, Any]]], settings["hooks"])
    return [
        str(h["command"]) for event in groups.values() for g in event for h in cast(list[dict[str, Any]], g["hooks"])
    ]


def settings_commands() -> list[str]:
    return [command for command in all_settings_commands() if command.startswith("s=")]


def land_stop_command() -> str:
    found = [c for c in all_settings_commands() if "goals/test_land.py" in c]
    assert len(found) == 1, "no single Stop hook points at goals/test_land.py"
    return found[0]


def git_only_path(tmp_path: Path) -> str:
    bin_dir = tmp_path / "git-only"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("git", "cat", "tr"):
        found = shutil.which(tool)
        assert found, tool
        if not (bin_dir / tool).exists():
            (bin_dir / tool).symlink_to(found)
    return str(bin_dir)


def stop(cwd: Path, tmp_path: Path, active: bool = False) -> subprocess.CompletedProcess[str]:
    event = {"hook_event_name": "Stop", "stop_hook_active": active, "cwd": str(cwd)}
    return run_command(land_stop_command(), cwd, cwd, event, git_only_path(tmp_path))


def test_the_land_stop_hook_nudges_once_from_a_branch_with_only_git(tmp_path: Path) -> None:
    repo = other_repo(tmp_path)
    (repo / "goals").mkdir()
    (repo / "goals" / "test_land.py").write_text("")
    nudged = stop(repo, tmp_path)
    assert (nudged.returncode, nudged.stderr != "") == (2, True)
    let_through = stop(repo, tmp_path, active=True)
    assert (let_through.returncode, let_through.stderr) == (0, "")


def test_the_land_stop_hook_is_quiet_on_the_trunk_and_where_the_goal_is_absent(tmp_path: Path) -> None:
    repo = other_repo(tmp_path)
    assert (stop(repo, tmp_path).returncode, stop(repo, tmp_path).stderr) == (0, "")
    (repo / "goals").mkdir()
    (repo / "goals" / "test_land.py").write_text("")
    for args in (
        ["update-ref", "refs/remotes/origin/trunk", "HEAD"],
        ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"],
        ["checkout", "-q", "-b", "trunk"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    assert (stop(repo, tmp_path).returncode, stop(repo, tmp_path).stderr) == (0, "")
    subprocess.run(["git", "checkout", "-q", "-b", "main"], cwd=repo, check=True)
    assert stop(repo, tmp_path).returncode == 2


def guard_command() -> str:
    found = [c for c in settings_commands() if c.startswith("s=scripts/hooks/guard.py;")]
    assert len(found) == 1, "no single hook runs the guard"
    return found[0]


def run_command(
    command: str, cwd: Path, project_dir: Path, event: Mapping[str, object], path: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)} | ({"PATH": path} if path else {})
    return subprocess.run(
        ["/bin/sh", "-c", command],
        input=json.dumps(event),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def other_repo(tmp_path: Path) -> Path:
    path = tmp_path / "scratch"
    path.mkdir()
    init_repo(path, "work/x")
    return path


def recording_uv(tmp_path: Path) -> tuple[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "uv-cwd"
    (bin_dir / "uv").write_text(f'#!/bin/sh\npwd > "{record}"\n')
    (bin_dir / "uv").chmod(0o755)
    return f"{bin_dir}:/usr/bin:/bin", record


def test_every_hook_finds_the_repo_from_its_cwd_or_else_the_project_dir(tmp_path: Path) -> None:
    path, record = recording_uv(tmp_path)
    scratch = other_repo(tmp_path)
    for cwd, project_dir in ((ROOT / "scripts", scratch), (scratch, ROOT)):
        for command in settings_commands():
            record.unlink(missing_ok=True)
            result = run_command(command, cwd, project_dir, {}, path)
            assert result.returncode == 0, (command, result.stderr)
            assert Path(record.read_text().strip()).resolve() == ROOT, command


def test_the_guard_judges_from_the_repo_when_the_project_dir_is_a_scratch_folder(tmp_path: Path) -> None:
    scratch = other_repo(tmp_path)
    push_main = {"tool_name": "Bash", "tool_input": {"command": "git push --force origin main"}}
    status = {"tool_name": "Bash", "tool_input": {"command": "git status"}}
    denied = run_command(guard_command(), ROOT / "scripts", scratch, push_main)
    allowed = run_command(guard_command(), ROOT / "scripts", scratch, status)
    assert (denied.returncode, allowed.returncode) == (0, 0), denied.stderr + allowed.stderr
    assert (decision(denied), decision(allowed)) == ("deny", None)


def test_a_hook_that_cannot_find_its_script_fails_before_running_it(tmp_path: Path) -> None:
    path, record = recording_uv(tmp_path)
    scratch = other_repo(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for command in settings_commands():
        result = run_command(command, scratch, elsewhere, {}, path)
        script = command.split(";", 1)[0].removeprefix("s=")
        assert result.returncode == (2 if script.endswith("guard.py") else 1), command
        assert not record.exists()
