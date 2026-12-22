"""devtools/publish-devtools.sh offline: a fake gcloud and uv on PATH record what the script asks the registry to do."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
VERSION = "9.9.9"
FILE = f"devtools-{VERSION}-py3-none-any.whl"
PIN = re.compile(r"^devtools (\S+) (\S+) ([0-9a-f]{64})$", re.MULTILINE)

GCLOUD = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *"versions list"*) cat "$FAKE_REGISTRY/versions" 2>/dev/null; exit 0;;
  *"generic upload"*)
    for a in "$@"; do case $a in --source=*) cp "${a#--source=}" "$FAKE_REGISTRY/stored.whl";; esac; done; exit 0;;
  *"generic download"*)
    for a in "$@"; do case $a in --destination=*) d=${a#--destination=};; --name=*) n=${a#--name=};; esac; done
    cp "$FAKE_REGISTRY/stored.whl" "$d/$n";;
esac
"""

UV = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
while [ $# -gt 0 ]; do case $1 in --out-dir) out=$2; shift;; esac; shift; done
printf 'wheel-bytes-%s' "${WHEEL_BODY:-a}" > "$out/devtools-9.9.9-py3-none-any.whl"
"""


@pytest.fixture
def box(tmp_path: Path) -> dict[str, Path]:
    tool = tmp_path / "devtools"
    tool.mkdir()
    shutil.copy(REPO / "publish-devtools.sh", tool)
    shutil.copy(REPO / "setup.sh", tool)
    (tool / "pyproject.toml").write_text(f'[project]\nname = "devtools"\nversion = "{VERSION}"\n')
    fake = tmp_path / "bin"
    fake.mkdir()
    for name, body in (("gcloud", GCLOUD), ("uv", UV)):
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    registry = tmp_path / "registry"
    registry.mkdir()
    return {"tool": tool, "fake": fake, "registry": registry, "log": tmp_path / "log"}


def run(box: dict[str, Path], body: str = "a") -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": f"{box['fake']}:/usr/bin:/bin",
        "FAKE_LOG": str(box["log"]),
        "FAKE_REGISTRY": str(box["registry"]),
        "WHEEL_BODY": body,
    }
    return subprocess.run(
        ["bash", str(box["tool"] / "publish-devtools.sh")], env=env, capture_output=True, text=True, check=False
    )


def test_uploads_the_wheel_by_its_own_name_and_rewrites_the_pin(box: dict[str, Path]) -> None:
    done = run(box)

    assert done.returncode == 0, done.stderr
    upload = [line for line in box["log"].read_text().splitlines() if "generic upload" in line]
    assert len(upload) == 1
    line = upload[0]
    assert line.startswith("artifacts generic upload --repository=djdk-inc --location=us-west1 --project=djdk-inc")
    assert "--package=devtools" in line and f"--version={VERSION}" in line
    assert re.search(rf"--source=\S+/{re.escape(FILE)}$", line)
    assert "--destination-path" not in line
    pins = PIN.findall((box["tool"] / "setup.sh").read_text())
    assert len(pins) == 1
    version, file, sha = pins[0]
    assert (version, file) == (VERSION, FILE)
    assert (
        sha
        == subprocess.run(
            ["shasum", "-a", "256", str(box["registry"] / "stored.whl")], capture_output=True, text=True, check=True
        ).stdout.split()[0]
    )


def test_refuses_when_the_version_exists_with_other_content(box: dict[str, Path]) -> None:
    (box["registry"] / "versions").write_text(
        f"projects/djdk-inc/locations/us-west1/repositories/djdk-inc/packages/devtools/versions/{VERSION}\n"
    )
    (box["registry"] / "stored.whl").write_bytes(b"older bytes")
    before = (box["tool"] / "setup.sh").read_text()

    done = run(box)

    assert done.returncode != 0
    assert "already exists" in done.stderr
    assert not any("generic upload" in line for line in box["log"].read_text().splitlines())
    assert (box["tool"] / "setup.sh").read_text() == before


def test_an_existing_version_with_identical_content_is_not_uploaded_again(box: dict[str, Path]) -> None:
    (box["registry"] / "versions").write_text(f"projects/p/packages/devtools/versions/{VERSION}\n")
    (box["registry"] / "stored.whl").write_bytes(b"wheel-bytes-a")

    done = run(box)

    assert done.returncode == 0, done.stderr
    assert not any("generic upload" in line for line in box["log"].read_text().splitlines())
    assert FILE in (box["tool"] / "setup.sh").read_text()
