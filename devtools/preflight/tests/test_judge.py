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


def test_spec_never_grants_another_projects_secret(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", '[[secret]]\nname = "x"\nfallback = "stylist-data-sa-key"\n')
    assert "Secret Accessor on stylist-data-sa-key" not in spec(tmp_path)


def test_spec_rejects_an_identity_that_claims_another_project(tmp_path: Path) -> None:
    checkout(
        tmp_path, "golf", '[identity]\nproject = "stylist"\n[[secret]]\nname = "x"\nfallback = "stylist-data-sa-key"\n'
    )
    assert 'Environment "stylist"' not in spec(tmp_path)


def test_spec_fleet_lists_only_checked_out_repos(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", "")
    fleet = spec(tmp_path).split('Environment "Fleet"')[1]
    assert fleet.splitlines()[1].strip() == "Repositories: djdk-inc/shopping"


def test_spec_survives_one_bad_preflight_toml(tmp_path: Path) -> None:
    checkout(tmp_path, "shopping", "")
    checkout(tmp_path, "india", 'repos = ["x"\n')
    assert 'Environment "shopping"' in spec(tmp_path)


def test_spec_names_env_secrets(tmp_path: Path) -> None:
    checkout(tmp_path, "hotel", '[[secret]]\nname = "x"\nenv = "HOTEL_TOKEN"\n')
    assert "HOTEL_TOKEN" in spec(tmp_path)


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
