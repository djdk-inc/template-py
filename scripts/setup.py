import hashlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / ".venv" / "bin"
USER_BIN = Path.home() / ".local" / "bin"
DOWNLOADS = ROOT / "work" / "setup"
MANIFEST = ROOT / "tools" / "binaries.toml"


@dataclass(frozen=True)
class Binary:
    name: str
    version: str
    asset_url: str
    asset: str
    checksums_url: str
    dest: Path = BIN


def platform_key() -> str:
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "arm64": "arm64" if sys.platform == "darwin" else "aarch64"}.get(machine, machine)
    return f"{sys.platform}-{arch}"


def binaries() -> list[Binary]:
    key = platform_key()
    found: list[Binary] = []
    for name, spec in tomllib.loads(MANIFEST.read_text(encoding="utf-8")).items():
        version = str(spec["version"])
        assets: dict[str, str] = spec["assets"]
        if key not in assets:
            raise SystemExit(f"setup: {name} has no release asset for {key} in {MANIFEST.name}")
        base = str(spec["base"]).format(version=version)
        asset = assets[key].format(version=version)
        checksums = str(spec["checksums"]).format(version=version)
        dest = USER_BIN if spec.get("dir") == "user" else BIN
        found.append(Binary(name, version, f"{base}/{asset}", asset, f"{base}/{checksums}", dest))
    return found


def installed_version(binary: Binary) -> bool:
    path = binary.dest / binary.name
    if not path.exists():
        return False
    result = subprocess.run([str(path), "--version"], capture_output=True, text=True, check=False)
    return binary.version in result.stdout + result.stderr


def download(url: str, target: Path) -> None:
    subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(target), url], check=True)


def expected_sha256(checksums: Path, asset: str) -> str:
    for line in checksums.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset:
            return parts[0]
    raise SystemExit(f"setup: {asset} is not listed in {checksums.name}")


def install(binary: Binary) -> None:
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    archive = DOWNLOADS / binary.asset
    checksums = DOWNLOADS / f"{binary.name}-{binary.version}-checksums.txt"
    download(binary.asset_url, archive)
    download(binary.checksums_url, checksums)
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != expected_sha256(checksums, binary.asset):
        raise SystemExit(f"setup: {binary.asset} failed its sha256 check")
    with tarfile.open(archive) as tar:
        member = next((m for m in tar.getmembers() if Path(m.name).name == binary.name and m.isfile()), None)
        if member is None:
            raise SystemExit(f"setup: {binary.asset} holds no {binary.name} binary")
        source = tar.extractfile(member)
        if source is None:
            raise SystemExit(f"setup: cannot read {binary.name} from {binary.asset}")
        binary.dest.mkdir(parents=True, exist_ok=True)
        target = binary.dest / binary.name
        with target.open("wb") as out:
            shutil.copyfileobj(source, out)
        target.chmod(0o755)
    archive.unlink()
    checksums.unlink()


def install_hooks(root: Path = ROOT) -> str:
    if not (root / ".git").exists():
        return "hooks: skipped (not a git checkout)"
    git_path = ["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks"]
    hooks = Path(subprocess.run(git_path, cwd=root, check=True, capture_output=True, text=True).stdout.strip())
    for sample in hooks.glob("*.sample"):
        sample.unlink()
    subprocess.run([str(BIN / "lefthook"), "install"], cwd=root, check=True, capture_output=True)
    return "hooks: lefthook installed"


UV_CONFIG = Path.home() / ".config" / "uv" / "uv.toml"
AR_HOST = "us-west1-python.pkg.dev"
UV_CONFIG_TEXT = f"""keyring-provider = "subprocess"

[[index]]
name = "python"
url = "https://oauth2accesstoken@{AR_HOST}/djdk-inc/python/simple/"
explicit = true
authenticate = "always"
"""


def artifact_registry_auth(config: Path = UV_CONFIG) -> str:
    """Mac only: let uv fetch wheels from the private Artifact Registry `python` repo using gcloud credentials.

    Installs `keyring` with the Artifact Registry plugin as a uv tool and points uv's user config at it. The config
    holds no secret: the token comes from gcloud at each request.
    The index is explicit, never default: a default index would replace PyPI for projects that declare no index.
    """
    if sys.platform != "darwin":
        return "uv artifact registry auth: skipped (not macOS)"
    tools = subprocess.run(["uv", "tool", "list"], capture_output=True, text=True, check=True).stdout
    if "keyring" not in tools:
        subprocess.run(
            ["uv", "tool", "install", "keyring", "--with", "keyrings.google-artifactregistry-auth"], check=True
        )
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(UV_CONFIG_TEXT, encoding="utf-8")
    elif AR_HOST not in config.read_text(encoding="utf-8"):
        raise SystemExit(f"setup: {config} exists without the {AR_HOST} index; add it from UV_CONFIG_TEXT")
    elif "default = true" in config.read_text(encoding="utf-8"):
        config.write_text(
            config.read_text(encoding="utf-8").replace("default = true", "explicit = true"), encoding="utf-8"
        )
    return "uv artifact registry auth: configured"


DEVTOOLS = "git+https://github.com/djdk-inc/template-py@main#subdirectory=devtools"


def install_devtools() -> str:
    """Reinstall the owner's tools from template-py main, so no session runs an older copy."""
    subprocess.run(["uv", "tool", "install", "--quiet", "--force", "--refresh", DEVTOOLS], check=True)
    return "devtools: current template-py main installed"


def run(hooks: bool) -> list[str]:
    lines: list[str] = [artifact_registry_auth()]
    for binary in binaries():
        if installed_version(binary):
            lines.append(f"{binary.name} {binary.version}: present")
        else:
            install(binary)
            lines.append(f"{binary.name} {binary.version}: installed into {binary.dest}")
    if hooks:
        lines.append(install_hooks())
        lines.append(install_devtools())
    return lines


def main() -> None:
    hook = "--hook" in sys.argv
    try:
        lines = run(hooks="--binaries" not in sys.argv)
    except (SystemExit, subprocess.CalledProcessError, OSError) as error:
        message = f"setup failed: {error}"
        if not hook:
            raise SystemExit(message) from error
        sys.stdout.write(f"{message}\nRun `uv run --locked python scripts/setup.py` to see the full error.\n")
        return
    if not hook:
        sys.stdout.write("\n".join(lines) + "\n")
    if not hook and "--binaries" not in sys.argv:
        sys.stdout.flush()
        subprocess.run([sys.executable, str(ROOT / "scripts" / "repo_settings.py")], check=False)
    on_branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=False
    )
    if on_branch.stdout.startswith("work/fr-"):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "fr_run.py"), "start"], check=False)


if __name__ == "__main__":
    main()
