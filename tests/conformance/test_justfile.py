import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RECIPE = re.compile(r"^([a-z][\w-]*)[^:\n]*:\s*$", re.MULTILINE)
FRONT_DOOR = ("build", "test", "release")
LOGIC = re.compile(r"[|;&<>]|\bif\b|\bfor\b|\bwhile\b|`")


def bodies() -> dict[str, list[str]]:
    lines = (ROOT / "justfile").read_text(encoding="utf-8").splitlines()
    found: dict[str, list[str]] = {}
    current = ""
    for line in lines:
        if line and not line[0].isspace():
            match = RECIPE.match(line)
            current = match.group(1) if match else ""
            if current:
                found[current] = []
        elif current and line.strip():
            found[current].append(line.strip())
    return found


def test_justfile_defines_the_front_door_recipes() -> None:
    assert set(FRONT_DOOR) <= set(bodies())


def test_each_front_door_recipe_is_one_call_without_logic() -> None:
    for name in FRONT_DOOR:
        body = bodies()[name]
        assert len(body) == 1, name
        assert not LOGIC.search(body[0]), (name, body[0])


def test_just_is_pinned_in_the_binary_manifest() -> None:
    manifest = tomllib.loads((ROOT / "tools" / "binaries.toml").read_text(encoding="utf-8"))
    assert manifest["just"]["checksums"] == "SHA256SUMS"
    assert set(manifest["just"]["assets"]) >= {"darwin-arm64", "linux-x86_64"}
