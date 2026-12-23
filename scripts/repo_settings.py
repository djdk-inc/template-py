import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = re.compile(r"github\.com[:/](djdk-inc/[A-Za-z0-9._-]+?)(?:\.git)?/?$")
REPOSITORY: dict[str, bool | str] = {
    "delete_branch_on_merge": True,
    "allow_auto_merge": True,
    "allow_squash_merge": True,
    "allow_merge_commit": True,
    "allow_rebase_merge": True,
    "allow_update_branch": False,
    "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
    "squash_merge_commit_message": "COMMIT_MESSAGES",
    "merge_commit_title": "MERGE_MESSAGE",
    "merge_commit_message": "PR_TITLE",
    "has_issues": True,
    "has_projects": True,
    "has_discussions": False,
    "web_commit_signoff_required": False,
}
WORKFLOW: dict[str, bool | str] = {
    "default_workflow_permissions": "read",
    "can_approve_pull_request_reviews": False,
}


def fields(values: dict[str, bool | str]) -> list[str]:
    args: list[str] = []
    for key, value in values.items():
        if isinstance(value, bool):
            args += ["-F", f"{key}={str(value).lower()}"]
        else:
            args += ["-f", f"{key}={value}"]
    return args


def api(args: list[str]) -> dict[str, Any]:
    done = subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=True, timeout=30)
    return cast(dict[str, Any], json.loads(done.stdout or "{}"))


def differing(current: dict[str, Any], wanted: dict[str, bool | str]) -> list[str]:
    return [key for key, value in wanted.items() if current.get(key) != value]


def converge(path: str, method: str, wanted: dict[str, bool | str]) -> list[str]:
    if not differing(api([path]), wanted):
        return []
    api(["-X", method, path, *fields(wanted)])
    return differing(api([path]), wanted)


def origin_repo(root: Path) -> str | None:
    done = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True, check=False)
    found = ORIGIN.search(done.stdout.strip())
    return found.group(1) if found else None


def apply(root: Path = ROOT) -> str:
    repo = origin_repo(root)
    if repo is None:
        return "repo settings: skipped (origin is not a djdk-inc repository)"
    try:
        left = converge(f"repos/{repo}", "PATCH", REPOSITORY)
        left += converge(f"repos/{repo}/actions/permissions/workflow", "PUT", WORKFLOW)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return f"repo settings: NOT applied to {repo} ({type(error).__name__}); rerun setup with an admin gh login"
    if left:
        return f"repo settings: {repo} applied except {', '.join(left)}, which GitHub did not accept"
    return f"repo settings: {repo} matches the djdk-inc standard"


if __name__ == "__main__":
    sys.stdout.write(apply() + "\n")
