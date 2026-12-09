import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Options:
    bump: str = "patch"
    notes: str | None = None
    dry_run: bool = False


def git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed\n{result.stderr.strip()}")
    return result.stdout.strip()


def run(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, check=False)
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(command)} exited {result.returncode}")


def parse_args(argv: list[str]) -> Options:
    options = Options()
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--bump":
            if index + 1 >= len(argv) or argv[index + 1] not in ("patch", "minor"):
                raise SystemExit("--bump takes patch or minor; x is a named release only the owner cuts")
            options.bump = argv[index + 1]
            index += 2
        elif arg == "--notes":
            if index + 1 >= len(argv):
                raise SystemExit("--notes needs a file path")
            options.notes = argv[index + 1]
            index += 2
        elif arg == "--dry-run":
            options.dry_run = True
            index += 1
        else:
            raise SystemExit(f"unknown argument: {arg}")
    return options


def bump(root: Path, next_version: str) -> list[str]:
    pyproject = root / "pyproject.toml"
    lock = root / "uv.lock"
    name = str(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"])
    edits = [(pyproject, re.compile(r'^(version = ")[^"]+"', flags=re.MULTILINE))]
    if lock.is_file():
        edits.append((lock, re.compile(rf'(\[\[package\]\]\nname = "{re.escape(name)}"\nversion = ")[^"]+"')))
    for path, pattern in edits:
        updated, count = pattern.subn(rf'\g<1>{next_version}"', path.read_text(encoding="utf-8"), count=1)
        if count != 1:
            raise SystemExit(f"could not find {name}'s version in {path.name}")
        path.write_text(updated, encoding="utf-8")
    return [path.name for path, _ in edits]


def trunk_of(root: Path) -> tuple[str, str]:
    named = git(["for-each-ref", "--count=1", "--format=%(symref:lstrip=2)", "refs/remotes/*/HEAD"], root)
    if "/" not in named:
        raise SystemExit("no remote HEAD names the trunk; run `git remote set-head origin --auto`")
    remote, trunk = named.split("/", 1)
    return remote, trunk


def version_at(root: Path, ref: str) -> str:
    return str(tomllib.loads(git(["show", f"{ref}:pyproject.toml"], root))["project"]["version"])


def main() -> None:
    options = parse_args(sys.argv[1:])
    root = Path(git(["rev-parse", "--show-toplevel"], Path.cwd()))
    if git(["status", "--porcelain"], root):
        raise SystemExit("working tree is dirty")
    remote, trunk = trunk_of(root)
    git(["fetch", remote], root)
    local = git(["rev-parse", "HEAD"], root)
    tracked = git(["rev-parse", f"{remote}/{trunk}"], root)
    if local != tracked:
        raise SystemExit(f"HEAD ({local}) is not {remote}/{trunk} ({tracked}): releases are cut from the trunk")
    started_on = git(["branch", "--show-current"], root)
    pyproject = root / "pyproject.toml"
    raw = pyproject.read_text(encoding="utf-8")
    data = tomllib.loads(raw)
    name = str(data["project"]["name"])
    version = str(data["project"]["version"])
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise SystemExit(f"pyproject.toml version is not x.y.z: {version}")
    x, y, z = int(parts[0]), int(parts[1]), int(parts[2])
    next_version = f"{x}.{y + 1}.0" if options.bump == "minor" else f"{x}.{y}.{z + 1}"
    tag = f"v{next_version}"
    branch = f"release/{tag}"
    if git(["tag", "--list", tag], root):
        raise SystemExit(f"tag {tag} already exists locally")
    if git(["ls-remote", "--tags", remote, tag], root):
        raise SystemExit(f"tag {tag} already exists on {remote}")
    sys.stdout.write(f"release plan: {name} {version} -> {next_version} ({options.bump} bump), {branch} via land\n")
    if options.dry_run:
        sys.stdout.write("dry run: nothing bumped, built, or published\n")
        return
    lander = shutil.which("land")
    if lander is None:
        raise SystemExit("land is not on PATH: the trunk moves only through land (TEMPLATE_DEV_TOOLS=1 installs it)")
    git(["switch", "--quiet", "-c", branch], root)
    bumped = bump(root, next_version)
    run(["uv", "run", "--frozen", "python", "scripts/build.py"], root)
    run(["uv", "run", "--frozen", "python", "scripts/gate.py", "--full"], root)
    release_dir = root / "release"
    release_dir.mkdir(parents=True, exist_ok=True)
    archive_base = str(release_dir / f"{name}-{next_version}")
    artifact = Path(shutil.make_archive(archive_base, "zip", root_dir=root / "dist", base_dir="."))
    git(["add", *bumped], root)
    git(["commit", "--quiet", "-m", f"release: {tag} ({options.bump})"], root)
    git(["push", "--quiet", "-u", remote, branch], root)
    run([lander, branch], root)
    git(["fetch", remote], root)
    landed = git(["rev-parse", f"{remote}/{trunk}"], root)
    if version_at(root, landed) != next_version:
        raise SystemExit(f"land did not take {branch}: {remote}/{trunk} is {landed} at {version_at(root, landed)}")
    git(["tag", "-a", tag, "-m", tag, landed], root)
    git(["push", "--quiet", remote, tag], root)
    if started_on:
        git(["switch", "--quiet", started_on], root)
        git(["merge", "--quiet", "--ff-only", landed], root)
    else:
        git(["switch", "--quiet", "--detach", landed], root)
    git(["branch", "--quiet", "-D", branch], root)
    git(["push", "--quiet", remote, "--delete", branch], root)
    gh_args = ["gh", "release", "create", tag, str(artifact), "--title", tag]
    if options.notes is not None:
        gh_args += ["--notes-file", options.notes]
    else:
        gh_args.append("--generate-notes")
    run(gh_args, root)
    view = subprocess.run(
        ["gh", "release", "view", tag, "--json", "url", "--jq", ".url"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if view.returncode != 0:
        raise SystemExit(f"release {tag} was created but could not be read back")
    sys.stdout.write(f"released {tag}: {view.stdout.strip()}\n")


if __name__ == "__main__":
    main()
