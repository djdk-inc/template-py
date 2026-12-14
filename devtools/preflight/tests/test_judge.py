from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from preflight import guard, record, spec

RED = "preflight FAIL git-history djdk-inc/x: run git fetch --unshallow origin"


def red_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    record(path, False, [RED], [RED])
    return path


def test_edit_into_a_red_repo_from_a_cwd_outside_it_is_denied(tmp_path: Path) -> None:
    root = red_repo(tmp_path / "repo")
    (tmp_path / "elsewhere").mkdir()
    event = {"tool_name": "Edit", "tool_input": {"file_path": str(root / "a.py")}, "cwd": str(tmp_path / "elsewhere")}
    assert guard(event) is not None


def test_git_dash_C_into_a_red_repo_from_outside_is_denied(tmp_path: Path) -> None:
    root = red_repo(tmp_path / "repo")
    event = {"tool_name": "Bash", "tool_input": {"command": f"git -C {root} push"}, "cwd": str(tmp_path)}
    assert guard(event) is not None


def test_a_corrupt_red_state_holds_writes_and_never_crashes(tmp_path: Path) -> None:
    root = red_repo(tmp_path / "repo")
    state = root / ".git" / "preflight" / "state.json"
    state.write_text(state.read_text()[:20])
    event = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(root)}
    done = subprocess.run(
        [sys.executable, "-m", "preflight", "--guard"],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
        check=False,
    )
    assert done.returncode in (0, 2), done.stderr
    assert done.returncode == 2 or "deny" in done.stdout


def checkout(parent: Path, name: str, config: str) -> None:
    root = parent / name
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", f"https://github.com/djdk-inc/{name}"], check=True
    )
    (root / "preflight.toml").write_text(config)


def test_spec_never_grants_another_projects_secret(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", '[[secret]]\nname = "x"\nfallback = "stylist-data-sa-key"\n')
    assert "Secret Accessor on stylist-data-sa-key" not in spec(tmp_path)


def test_spec_rejects_an_identity_that_claims_another_project(tmp_path: Path) -> None:
    checkout(
        tmp_path, "golf", '[identity]\nproject = "stylist"\n[[secret]]\nname = "x"\nfallback = "stylist-data-sa-key"\n'
    )
    assert 'Environment "stylist"' not in spec(tmp_path)


def test_spec_fleet_lists_template_py(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", "")
    fleet = spec(tmp_path).split('Environment "Fleet"')[1]
    assert "djdk-inc/template-py" in fleet.splitlines()[1]


def test_spec_survives_one_bad_preflight_toml(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", "")
    checkout(tmp_path, "india", 'repos = ["x"\n')
    assert 'Environment "shopping"' in spec(tmp_path)


def test_spec_names_env_secrets(tmp_path: Path) -> None:
    checkout(tmp_path, "hotel", '[[secret]]\nname = "x"\nenv = "HOTEL_TOKEN"\n')
    assert "HOTEL_TOKEN" in spec(tmp_path)


def test_cd_into_a_red_repo_then_push_is_denied(tmp_path: Path) -> None:
    root = red_repo(tmp_path / "repo")
    event = {"tool_name": "Bash", "tool_input": {"command": f"cd {root} && git push"}, "cwd": str(tmp_path)}
    assert guard(event) is not None


def test_a_red_worktree_does_not_block_the_main_checkout(tmp_path: Path) -> None:
    main = tmp_path / "main"
    subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
    subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "w", str(work)], check=True)
    record(work, False, [RED], [RED])
    assert guard({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(main)}) is None
    assert guard({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(work)}) is not None


def test_spec_keeps_one_network_secret_per_host_with_its_type(tmp_path: Path) -> None:
    checkout(
        tmp_path,
        "trips",
        (
            '[[secret]]\nname = "duffel"\nprobe = "https://api.duffel.com/air/airlines"\n'
            '[[secret]]\nname = "drive"\nprobe = "https://www.googleapis.com/drive/v3/about"\n'
        ),
    )
    text = spec(tmp_path)
    assert "api.duffel.com: a network secret" in text
    assert 'www.googleapis.com: "GCP access token (with Service Account Key)"' in text


def test_spec_refuses_an_account_of_another_project(tmp_path: Path) -> None:
    checkout(tmp_path, "golf", '[identity]\naccount = "stylist-data@djdk-inc.iam.gserviceaccount.com"\n')
    assert "is not a golf account" in spec(tmp_path)


def test_the_recorded_guard_copy_runs_alone_with_no_network(tmp_path: Path) -> None:
    root = red_repo(tmp_path / "repo")
    copy = root / ".git" / "preflight" / "guard.py"
    event = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(root)}
    done = subprocess.run(
        [sys.executable, "-I", str(copy), "--guard"],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
