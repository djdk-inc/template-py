import json
import subprocess
from pathlib import Path
from typing import cast

from scripts.check import Rule, comment_failures

ROOT = Path(__file__).resolve().parent.parent.parent
CANARIES = {
    "no-comments": (".py", "# a comment\nVALUE = 1\n"),
    "no-comments-bash": (".sh", "#!/usr/bin/env bash\n# a comment\nset -eu\n"),
    "no-comments-yaml": (".yml", "# a comment\nkey: value\n"),
}
MARKED = {
    ".py": "VALUE = 1  # exception: mirrors the wire format\n",
    ".sh": "#!/usr/bin/env bash\nset -eu  # exception: mirrors the wire format\n",
    ".yml": "key: value  # exception: mirrors the wire format\n",
}


def scan(path: Path) -> tuple[int, list[str]]:
    result = subprocess.run(
        [str(ROOT / ".venv" / "bin" / "ast-grep"), "scan", "--json", "--config", str(ROOT / "sgconfig.yml"), str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, sorted({hit["ruleId"] for hit in cast(list[dict[str, str]], json.loads(result.stdout))})


def check(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), "scripts/check.py", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_every_rule_has_a_canary() -> None:
    rules = sorted(path.stem for path in (ROOT / "rules").glob("*.yml"))
    assert rules == sorted(CANARIES), f"rules without a canary, or canaries without a rule: {rules}"


def test_every_rule_rejects_its_canary(tmp_path: Path) -> None:
    for rule, (suffix, source) in CANARIES.items():
        canary = tmp_path / f"{rule.replace('-', '_')}{suffix}"
        canary.write_text(source)
        assert scan(canary) == (1, [rule]), f"{rule} let its canary through"


def test_a_marked_exception_passes(tmp_path: Path) -> None:
    for suffix, source in MARKED.items():
        canary = tmp_path / f"marked{suffix}"
        canary.write_text(source)
        assert scan(canary) == (0, []), f"{suffix}: a marked exception or shebang was rejected"


def test_the_extensionless_scripts_are_scanned_as_bash(tmp_path: Path) -> None:
    for script in ("pre-push", "gate"):
        canary = tmp_path / script
        canary.write_text(CANARIES["no-comments-bash"][1])
        assert scan(canary)[1] == ["no-comments-bash"], f"scripts/{script} is not scanned as Bash"


def test_toml_comments_are_rejected_outside_strings(tmp_path: Path) -> None:
    canary = tmp_path / "canary.toml"
    canary.write_text("# a comment\nkey = \"not # a comment\"\nother = '''\n# not a comment\n'''\n")
    assert check(canary).returncode == 1
    found = comment_failures(canary.parent, [canary.name])
    assert [(f.rule, f.path, f.line) for f in found] == [(Rule.TOML_COMMENTS, "canary.toml", 1)]


def test_toml_schema_and_marked_comments_pass(tmp_path: Path) -> None:
    canary = tmp_path / "marked.toml"
    canary.write_text("#:schema https://example.invalid/schema.json\nkey = 1  # exception: mirrors upstream\n")
    assert check(canary).returncode == 0


RUFF_CANARIES = {
    "S307": "eval('1')\n",
    "S102": "exec('x = 1')\n",
    "S602": "import subprocess\n\nsubprocess.run('ls', shell=True)\n",
    "S301": "import pickle\n\npickle.loads(b'')\n",
    "T201": "print(1)\n",
    "TID251": "import argparse\n\nargparse.ArgumentParser()\n",
}


def test_every_ruff_policy_rule_rejects_its_canary(tmp_path: Path) -> None:
    for code, source in RUFF_CANARIES.items():
        canary = tmp_path / f"{code.lower()}.py"
        canary.write_text(source)
        result = subprocess.run(
            [
                str(ROOT / ".venv" / "bin" / "ruff"),
                "check",
                "--output-format",
                "json",
                "--config",
                str(ROOT / "pyproject.toml"),
                str(canary),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        hits = cast(list[dict[str, str]], json.loads(result.stdout))
        assert code in {hit["code"] for hit in hits}, f"{code} let its canary through"
