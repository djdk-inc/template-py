"""preflight --spec (FR-12, FR-13): the environment settings David applies, printed from each repo's preflight.toml."""

from __future__ import annotations

import subprocess
from pathlib import Path

from preflight import spec


def checkout(parent: Path, name: str, config: str) -> None:
    root = parent / name
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", f"https://github.com/djdk-inc/{name}"], check=True
    )
    (root / "preflight.toml").write_text(config)


def test_spec_prints_one_environment_per_project_and_a_fleet(tmp_path: Path) -> None:
    checkout(
        tmp_path,
        "stylist",
        (
            '[identity]\naccount = "stylist-data@djdk-inc.iam.gserviceaccount.com"\n'
            '[[secret]]\nname = "drive"\nprobe = "https://www.googleapis.com/drive/v3/about"\nfallback = "stylist-data-sa-key"\n'
        ),
    )
    checkout(tmp_path, "medbot", 'repos = ["djdk-inc/template-py"]\n')
    checkout(tmp_path, "template-py", "")
    text = spec(tmp_path)
    assert 'Environment "stylist"' in text
    assert "Repositories: djdk-inc/stylist, djdk-inc/template-py" in text
    assert "www.googleapis.com" in text and "stylist-data@djdk-inc.iam.gserviceaccount.com" in text
    assert "Secret Accessor on stylist-data-sa-key only" in text
    assert 'Environment "medbot"' in text
    assert "Network secrets: none" in text
    assert 'Environment "Fleet"' in text
    assert "djdk-inc/medbot, djdk-inc/stylist, djdk-inc/template-py" in text
    assert "GitHub token" in text


def test_spec_defaults_the_account_to_the_project(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", '[[secret]]\nname = "sheet"\nfallback = "shopping-sheet-key"\n')
    assert "shopping-agent@djdk-inc.iam.gserviceaccount.com" in spec(tmp_path)
