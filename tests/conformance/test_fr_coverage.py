import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
FENCE = re.compile(r"^```.*?^```", flags=re.MULTILINE | re.DOTALL)
FR_BLOCK = re.compile(r"^#{2,4} (FR-\d+)\b(.*?)(?=^#{1,4} |\Z)", flags=re.MULTILINE | re.DOTALL)
DONE = re.compile(r"\*\*Status:\*\*\s*done\b", flags=re.IGNORECASE)
STATUS = re.compile(r"\*\*Status:\*\*\s*(.*)")
STATUSES = {"proposed", "in progress", "done", "dropped"}


def shipped_frs(product: str) -> list[str]:
    return [fr for fr, body in FR_BLOCK.findall(FENCE.sub("", product)) if DONE.search(body)]


def bad_statuses(product: str) -> list[str]:
    return [
        f"{fr}: {found.group(1).strip() if found else 'no status'}"
        for fr, body in FR_BLOCK.findall(FENCE.sub("", product))
        if not (found := STATUS.search(body)) or found.group(1).strip() not in STATUSES
    ]


def test_every_fr_has_a_known_status() -> None:
    assert bad_statuses((ROOT / "PRODUCT.md").read_text(encoding="utf-8")) == []
    assert bad_statuses("### FR-002: x\n\n- **Status:** shipped\n") == ["FR-002: shipped"]
    assert bad_statuses("### FR-003: x\n\n- **Outcome:** y\n") == ["FR-003: no status"]


def evidence() -> str:
    files = [*(ROOT / "tests").rglob("*.py"), *(ROOT / "evals").rglob("*.py"), *(ROOT / "goals").rglob("*.py")]
    return "\n".join(path.read_text(encoding="utf-8") for path in files if path.parent.name != "conformance")


def test_every_shipped_fr_is_named_by_a_test_or_eval() -> None:
    frs = shipped_frs((ROOT / "PRODUCT.md").read_text(encoding="utf-8"))
    corpus = evidence()
    uncovered = [fr for fr in frs if fr not in corpus]
    sys.stdout.write(f"FR coverage: {len(frs) - len(uncovered)}/{len(frs)} shipped FRs named by a test or eval\n")
    assert uncovered == [], f"shipped FRs no test or eval names: {uncovered}"


def test_the_parser_sees_shipped_frs_and_skips_examples() -> None:
    sample = "```md\n### FR-000: example\n- **Status:** done\n```\n\n### FR-001: real\n\n- **Status:** done\n"
    sample += "\n### FR-002: later\n\n- **Status:** proposed\n"
    assert shipped_frs(sample) == ["FR-001"]
