import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

DEVTOOLS = Path(__file__).resolve().parent.parent.parent
QUIET = {"data": {"type": "assistant", "text": "outcome PASS"}}
DONE = {"data": {"type": "assistant", "text": "marked done"}}
PROMPT = {"data": {"type": "permission_response"}}


@pytest.mark.parametrize(("events", "code"), [([QUIET, DONE], 0), ([QUIET, PROMPT, DONE], 1)])
def test_a_merge_stage_passes_only_with_no_permission_request(
    tmp_path: Path, events: list[dict[str, object]], code: int
) -> None:
    transcript = tmp_path / "run.jsonl"
    transcript.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    env = os.environ | {
        "FR29_TRANSCRIPT": str(transcript),
        "FR29_EVAL_PASS_PATTERN": "outcome PASS",
        "FR29_DONE_PATTERN": "marked done",
        "FR29_DUET_MESSAGE_PATTERN": "to-duet",
    }
    ran = subprocess.run(
        [sys.executable, "-m", "lifecycle", "fr29"],
        cwd=tmp_path,
        env=env | {"PYTHONPATH": str(DEVTOOLS)},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert ran.returncode == code, ran.stdout + ran.stderr
