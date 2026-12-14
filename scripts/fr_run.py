import json
import subprocess
from datetime import datetime
from pathlib import Path

import typer

app = typer.Typer(add_completion=False)
TAG = "FR-RUN"


def git(*args: str) -> str:
    ran = subprocess.run(["git", *args], capture_output=True, text=True, check=False, timeout=120)
    return ran.stdout.strip() if ran.returncode == 0 else ""


@app.command()
def start() -> None:
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    main = git("rev-parse", "origin/main")
    remote = bool(git("ls-remote", "--heads", "origin", branch))
    typer.echo(f"{TAG} start branch={branch} main={main} on_github={'yes' if remote else 'no'}")


def is_ancestor(commit: str, ref: str) -> bool:
    ran = subprocess.run(["git", "merge-base", "--is-ancestor", commit, ref], capture_output=True, check=False)
    return ran.returncode == 0


def epoch(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp())


def push_times(repo: str, branch: str) -> list[int]:
    ran = subprocess.run(
        ["gh", "api", f"repos/{repo}/events?per_page=100"], capture_output=True, text=True, check=False, timeout=120
    )
    if ran.returncode != 0:
        return []
    events = json.loads(ran.stdout)
    return sorted(
        epoch(event["created_at"])
        for event in events
        if event["type"] == "PushEvent" and event["payload"]["ref"] == f"refs/heads/{branch}"
    )


@app.command()
def commits() -> None:
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    git("fetch", "--quiet", "origin")
    url = git("remote", "get-url", "origin").removesuffix(".git")
    repo = "/".join(url.split("github.com")[-1].lstrip(":/").split("/")[-2:])
    pushes = push_times(repo, branch)
    base = git("merge-base", "origin/main", "HEAD")
    for line in git("log", "--reverse", "--format=%H %ct", f"{base}..HEAD").splitlines():
        sha, made = line.split()
        landed = is_ancestor(sha, f"origin/{branch}")
        lag = next((pushed - int(made) for pushed in pushes if pushed >= int(made)), None)
        typer.echo(f"{TAG} commit {sha} on_origin={'yes' if landed else 'no'} lag={'none' if lag is None else lag}")
    typer.echo(f"{TAG} main local={git('rev-parse', 'main')} origin={git('rev-parse', 'origin/main')}")


@app.command()
def cleanup() -> None:
    commits()
    for path in git("ls-tree", "-r", "--name-only", "origin/main", "PRODUCT").splitlines():
        typer.echo(f"{TAG} tree {path}")
    common = Path(git("rev-parse", "--git-common-dir")).resolve()
    root = common.parent
    paths = [root / "work" / "test-tmp", root / "logs", common / "land" / "tree"]
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree ") and Path(line.split(" ", 1)[1]) != root:
            paths.append(Path(line.split(" ", 1)[1]))
    for path in paths:
        if path.exists():
            typer.echo(f"{TAG} intermediate {path}")


if __name__ == "__main__":
    app()
