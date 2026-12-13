import json
import sys
from pathlib import Path
from typing import cast

sys.path.insert(0, "src/python")
sys.path.insert(0, ".")

from cases import CASES
from main import project_name
from traces import fr_versions, replay
from traces.cli import commands_of


def main() -> None:
    baseline = cast(dict[str, list[str]], json.loads(Path("evals/baseline.json").read_text(encoding="utf-8")))
    results: list[dict[str, str | bool]] = []
    for case in CASES:
        actual = project_name() if case.input == "project_name" else ""
        if case.input == "traces":
            summary = replay(Path("evals/fixtures/traces"), fr_versions(Path("PRODUCT.md")), commands_of(Path(".")))
            counts = summary.counts()
            actual = f"PASS={counts['PASS']} FAIL={counts['FAIL']}"
        results.append({"id": case.id, "pass": actual == case.expected, "expected": case.expected, "actual": actual})
    passing = [str(item["id"]) for item in results if item["pass"]]
    regressions = [item for item in baseline["passing"] if item not in passing]
    unrecorded = [item for item in passing if item not in baseline["passing"]]
    failures = [item for item in results if not item["pass"]]
    work = Path("work")
    work.mkdir(parents=True, exist_ok=True)
    payload = {"passing": passing, "failures": failures}
    (work / "evals.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if regressions or failures or unrecorded:
        ids = [item["id"] for item in failures]
        sys.stderr.write(
            f"evals failed: failures={ids} regressions={regressions} passing, not in evals/baseline.json={unrecorded}\n"
        )
        raise SystemExit(1)
    sys.stdout.write(f"evals passed: {len(passing)}/{len(results)} cases\n")


if __name__ == "__main__":
    main()
