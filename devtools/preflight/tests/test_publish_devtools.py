"""devtools/publish-devtools.sh offline: a fake gcloud and uv on PATH record what the script asks the registry to do."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
VERSION = "9.9.9"
FILE = f"devtools-{VERSION}-py3-none-any.whl"

GCLOUD = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *"versions list"*) cat "$FAKE_REGISTRY/versions" 2>/dev/null; exit 0;;
  *"generic upload"*)
    for a in "$@"; do case $a in --source=*) f=${a#--source=}; cp "$f" "$FAKE_REGISTRY/$(basename "$f")";; esac; done; exit 0;;
  *"generic download"*)
    for a in "$@"; do case $a in --destination=*) d=${a#--destination=};; --name=*) n=${a#--name=};; esac; done
    cp "$FAKE_REGISTRY/$n" "$d/$n";;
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


def test_publishes_the_wheel_and_its_name_as_the_current_version(box: dict[str, Path]) -> None:
    done = run(box)

    assert done.returncode == 0, done.stderr
    assert (box["registry"] / "latest.txt").read_text() == FILE
    assert (box["registry"] / FILE).read_bytes() == b"wheel-bytes-a"
    uploads = [line for line in box["log"].read_text().splitlines() if "generic upload" in line]
    assert len(uploads) == 2 and all("--version=current" in line for line in uploads)


def test_publishing_again_replaces_the_current_wheel(box: dict[str, Path]) -> None:
    run(box)
    done = run(box, "b")

    assert done.returncode == 0, done.stderr
    assert (box["registry"] / FILE).read_bytes() == b"wheel-bytes-b"
    assert "artifacts versions delete current" in box["log"].read_text()
