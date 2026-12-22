# /// script
# requires-python = "==3.12.*"
# dependencies = ["inspect-ai==0.3.297"]
#
# [[tool.uv.index]]
# name = "python"
# url = "https://oauth2accesstoken@us-west1-python.pkg.dev/djdk-inc/python/simple/"
# default = true
# ///
"""Run one FR setup eval in an environment that has inspect-ai; every sample is one assert.

    python runner.py <FR_n_SETUP_EVAL.py> <log dir>

Exit 0 only when the eval ran and every sample finished with no error. No model is called: the model is mockllm.
"""

# pyright: reportMissingImports=false, reportUnknownVariableType=false, reportUnknownMemberType=false
# pyright: reportUnknownArgumentType=false

import sys

from inspect_ai import eval as run


def main(path: str, logs: str) -> int:
    log = run(path, model="mockllm/model", log_dir=logs, display="none")[0]
    samples = log.samples or []
    failed = [sample for sample in samples if sample.error]
    for sample in samples:
        sys.stdout.write(f"{'FAIL' if sample.error else 'PASS'} {sample.id}\n")
        if sample.error:
            sys.stdout.write(f"     {sample.error.message.strip().splitlines()[-1][:300]}\n")
    ran = log.status == "success" and len(samples) == len(log.eval.dataset.sample_ids or []) and bool(samples)
    sys.stdout.write(f"setup eval: {len(samples) - len(failed)} of {len(samples)} pass, status {log.status}\n")
    return 0 if ran and not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
