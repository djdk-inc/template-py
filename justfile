default:
    @just --list

build:
    uv run --locked python scripts/build.py

test:
    uv run --locked python scripts/gate.py --full

gate:
    uv run --locked python scripts/gate.py

release *args:
    uv run --locked python scripts/release.py {{args}}

setup:
    uv sync --locked
    uv run --locked python scripts/setup.py
