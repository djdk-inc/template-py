import subprocess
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


@app.command()
def cleanup() -> None:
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
