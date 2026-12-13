import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
TRACES = ROOT / "src" / "python" / "traces"
FR = "FR-6"

PLANTED = {
    "name": "Avery Quinlan",
    "email": "avery.q@example.org",
    "phone": "(206) 555-0142",
    "address": "1420 Pine Street Apt 5",
    "code": "482913",
    "card": "4111 1111 1111 1111",
    "secret": "qx_demo_9aZ2kQ81mXc7Lr4tVb6NpWq3Ey5Hs0Ud",
}

SHOP = """
from traces import Recorder


def order(rec: Recorder, customer_email: str, item: str, qty: int) -> dict[str, object]:
    stock = rec.read("store", f"stock/{item}", lambda: {"item": item, "price": "$4.99", "left": 7})
    contact = rec.read("crm", "contact", lambda: {"first_name": "Avery", "last_name": "Quinlan",
        "note": "call (206) 555-0142 or avery.q@example.org, ship to 1420 Pine Street Apt 5"})
    when = rec.now()
    if stock["left"] < qty:
        raise LookupError(f"only {stock['left']} {item} left")
    receipt = rec.call("cart.add", {"item": item, "qty": qty, "email": customer_email},
        lambda: open("side-effects.log", "a").write(item + "\\n") and {"ok": True, "code": "482913"})
    print(f"added {qty} x {item} at {stock['price']} for {contact['note']} code 482913 at 05:42")
    return {"item": item, "qty": qty, "receipt": receipt, "day": when.date().isoformat(),
        "card": "4111 1111 1111 1111", "token": "Bearer qx_demo_9aZ2kQ81mXc7Lr4tVb6NpWq3Ey5Hs0Ud"}
"""

PRODUCT = """# Shop

## Feature requests

### FR-1: Orders land in the cart

- **Status:** open
- **Version:** 1

### FR-2: Stock is checked first

- **Status:** open
"""

RECORD = """
import sys
from traces import run
from shop import order
outcome, path = run("order", order, {"customer_email": sys.argv[1], "item": sys.argv[2], "qty": int(sys.argv[3])},
    frs=sys.argv[4].split(","))
print(path)
"""


def project(tmp: Path) -> Path:
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "shop"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        '[tool.traces.commands]\norder = "shop:order"\n',
        encoding="utf-8",
    )
    (tmp / "PRODUCT.md").write_text(PRODUCT, encoding="utf-8")
    (tmp / "shop.py").write_text(SHOP, encoding="utf-8")
    (tmp / "record.py").write_text(RECORD, encoding="utf-8")
    return tmp


def env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": f"{ROOT / 'src' / 'python'}:.", "TRACES_REDACT_NAMES": "Avery,Quinlan"}


def record(tmp: Path, item: str = "tofu", qty: int = 2, frs: str = "FR-1,FR-002") -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "record.py", PLANTED["email"], item, str(qty), frs],
        cwd=tmp,
        env=env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(Path(done.stdout.strip().splitlines()[-1]).read_text(encoding="utf-8"))


def traces(tmp: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TRACES), *args], cwd=tmp, env=env(), capture_output=True, text=True, check=False
    )


def statuses(done: subprocess.CompletedProcess[str]) -> list[str]:
    return [r["status"] for r in json.loads(done.stdout)["results"]]


def test_fr_6_a_run_leaves_one_trace_with_its_reads_calls_clock_and_frs(tmp_path: Path) -> None:
    trace = record(project(tmp_path))
    assert trace["format"] == "traces/1"
    assert trace["frs"] == {"FR-1": 1, "FR-2": 1}
    assert [r["source"] for r in trace["reads"]] == ["store", "crm"]
    assert [c["tool"] for c in trace["calls"]] == ["cart.add"]
    assert len(trace["clock"]) == 1
    assert trace["outcome"] == "ok"
    assert trace["result"]["qty"] == 2


def test_fr_6_no_planted_personal_detail_survives_and_plain_values_stay(tmp_path: Path) -> None:
    trace = record(project(tmp_path))
    text = json.dumps(trace)
    leaked = [kind for kind, value in PLANTED.items() if value.lower() in text.lower()]
    leaked += [part for part in ("Avery", "Quinlan", "1420 Pine") if part in text]
    assert leaked == []
    assert "$4.99" in text and "05:42" in text and "tofu" in text
    assert trace["inputs"]["customer_email"] == trace["calls"][0]["args"]["email"]
    run_id = "20261213T052643-checkout-coupons"
    assert record(tmp_path, item=run_id)["inputs"]["item"] == run_id


def test_fr_6_a_failed_run_still_leaves_its_trace(tmp_path: Path) -> None:
    trace = record(project(tmp_path), qty=9)
    assert trace["outcome"] == "fail"
    assert trace["error"].startswith("LookupError")
    assert trace["calls"] == []


def test_fr_6_unchanged_build_passes_without_running_a_side_effect(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp)
    record(tmp, qty=9)
    log = tmp / "side-effects.log"
    before = log.read_text(encoding="utf-8")
    done = traces(tmp, "replay", "--json")
    assert done.returncode == 0
    assert statuses(done) == ["PASS", "PASS"]
    assert log.read_text(encoding="utf-8") == before


def test_fr_6_a_changed_call_fails_and_names_the_divergence(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp)
    shop = tmp / "shop.py"
    shop.write_text(shop.read_text(encoding="utf-8").replace('"qty": qty,', '"qty": qty + 1,', 1), encoding="utf-8")
    done = traces(tmp, "replay", "--json")
    assert done.returncode == 1
    result = json.loads(done.stdout)["results"][0]
    assert result["status"] == "FAIL"
    assert result["reason"].startswith("call 1:")


def test_fr_6_a_version_bump_turns_only_that_frs_traces_to_re_record(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp, frs="FR-1")
    record(tmp, frs="FR-2")
    product = tmp / "PRODUCT.md"
    product.write_text(product.read_text(encoding="utf-8").replace("**Version:** 1", "**Version:** 2"), "utf-8")
    done = traces(tmp, "replay", "--json")
    assert done.returncode == 0
    by_fr = {tuple(r["frs"]): r["status"] for r in json.loads(done.stdout)["results"]}
    assert by_fr == {("FR-1",): "RE-RECORD", ("FR-2",): "PASS"}


def test_fr_6_unknown_format_and_missing_command_are_not_replayable(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    trace = record(tmp)
    folder = tmp / "traces"
    (folder / "old.json").write_text(json.dumps({**trace, "format": "traces/0"}), encoding="utf-8")
    (folder / "gone.json").write_text(json.dumps({**trace, "command": "refund"}), encoding="utf-8")
    results = json.loads(traces(tmp, "replay", "--json").stdout)["results"]
    found = {r["name"]: r["status"] for r in results}
    assert found["old"] == "NOT-REPLAYABLE" and found["gone"] == "NOT-REPLAYABLE"


def test_fr_6_a_fixed_failure_is_changed_not_failed(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp, qty=9)
    shop = tmp / "shop.py"
    shop.write_text(shop.read_text(encoding="utf-8").replace('stock["left"] < qty', "False"), encoding="utf-8")
    done = traces(tmp, "replay", "--json")
    assert done.returncode == 0
    assert statuses(done) == ["CHANGED"]


MINER = """
import json
from pathlib import Path
from traces import Mined


def adapt(source: Path):
    for path in sorted(source.glob("*.json")):
        run = json.loads(path.read_text())
        frs = {fr: 1 for fr in run["frs"]}
        if "trace" in run:
            yield Mined(path.stem, run["command"], run["label"], run["why"], frs, run["trace"])
        else:
            yield {"name": path.stem, "command": run["command"], "polarity": run["label"], "why": run["why"],
                   "frs": frs, "why_not": run["why_not"]}
"""


def test_fr_6_mining_lists_every_past_run_once_with_reasons_and_redacts(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    good = record(tmp)
    past = tmp / "past"
    past.mkdir()
    old: dict[str, dict[str, Any]] = {
        "r1": {"command": "order", "label": "positive", "why": "ended ok", "frs": ["FR-1"], "trace": good},
        "r2": {
            "command": "order",
            "label": "negative",
            "why": f"stopped, mail {PLANTED['email']}",
            "frs": ["FR-2"],
            "why_not": "the run kept no screens",
        },
        "r3": {
            "command": "order",
            "label": "positive",
            "why": "ended ok",
            "frs": ["FR-1"],
            "why_not": "the run kept no screens",
        },
    }
    for name, run in old.items():
        (past / f"{name}.json").write_text(json.dumps(run), encoding="utf-8")
    (tmp / "miner.py").write_text(MINER, encoding="utf-8")
    done = traces(tmp, "mine", "past", "--adapter", "miner:adapt", "--out", "mined")
    assert done.returncode == 0, done.stderr
    assert sorted(p.stem for p in (tmp / "mined").glob("*.json")) == ["r1", "r2", "r3"]
    assert PLANTED["email"] not in "".join(p.read_text(encoding="utf-8") for p in (tmp / "mined").glob("*"))
    replayed = json.loads(traces(tmp, "replay", "mined", "--json").stdout)
    assert [r["reason"] for r in replayed["results"]].count("the run kept no screens") == 2
    assert replayed["counts"] == {"PASS": 1, "FAIL": 0, "RE-RECORD": 0, "CHANGED": 0, "NOT-REPLAYABLE": 2}


GREET = """
from traces import Recorder


def greet(rec: Recorder, customer: str) -> str:
    contact = rec.read("crm", f"contacts/{customer}", lambda: {"name": "Kwame Mensah",
        "email": "kwame.m@example.net", "phone": "+1 604 555 0199", "notes": "Kwame prefers mornings"})
    first = contact["name"].split()[0]
    rec.call("mail.send", {"customer": customer, "to": contact["email"], "body": f"Hi {first}, your order shipped"},
        lambda: open("side-effects.log", "a").write("sent\\n") and {"sent": True})
    print(f"emailed {contact['name']} for {customer}")
    return f"done for {contact['name']}"
"""


def test_fr_6_names_learned_from_a_record_and_redacted_ids_still_replay(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "greet"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        '[tool.traces.commands]\ngreet = "greet:greet"\n',
        encoding="utf-8",
    )
    (tmp_path / "greet.py").write_text(GREET, encoding="utf-8")
    script = "from traces import run\nfrom greet import greet\nprint(run('greet', greet, {'customer': 'c7'})[1])\n"
    plain_env = {k: v for k, v in env().items() if k != "TRACES_REDACT_NAMES"}
    plain_env["TRACES_NAMES_FILE"] = str(tmp_path / "no-names.txt")
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, env=plain_env, capture_output=True, text=True, check=True
    )
    text = Path(done.stdout.strip().splitlines()[-1]).read_text(encoding="utf-8")
    assert [part for part in ("Kwame", "Mensah", "kwame.m", "555 0199") if part in text] == []
    replayed = subprocess.run(
        [sys.executable, str(TRACES), "replay", "--json"],
        cwd=tmp_path,
        env=plain_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert statuses(replayed) == ["PASS"], replayed.stdout


EARLY = """
from traces import Recorder


def ship(rec: Recorder, customer: str) -> str:
    note = rec.read("desk", "note", lambda: "Marisol Fujimori asked twice about Thursday")
    contact = rec.read("crm", f"contacts/{customer}", lambda: {"name": "Marisol Fujimori",
        "address": "8653 Lakeview Avenue", "phone": "206-555-0177"})
    body = f"Hi {contact['name'].split()[0]}, it ships to {contact['address']}. {note}"
    rec.call("mail.send", {"body": body}, lambda: {"sent": True})
    return body
"""


def test_fr_6_late_learned_names_and_sentence_addresses_keep_one_placeholder(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "ship"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        '[tool.traces.commands]\nship = "ship:ship"\n',
        encoding="utf-8",
    )
    (tmp_path / "ship.py").write_text(EARLY, encoding="utf-8")
    script = "from traces import run\nfrom ship import ship\nprint(run('ship', ship, {'customer': 'cust-4471'})[1])\n"
    for names in ("", "Marisol Fujimori"):
        plain_env = {**env(), "TRACES_REDACT_NAMES": names, "TRACES_NAMES_FILE": str(tmp_path / "none.txt")}
        done = subprocess.run(
            [sys.executable, "-c", script], cwd=tmp_path, env=plain_env, capture_output=True, text=True, check=True
        )
        trace = json.loads(Path(done.stdout.strip().splitlines()[-1]).read_text(encoding="utf-8"))
        text = json.dumps(trace)
        assert [part for part in ("Marisol", "Fujimori", "8653", "cust-4471") if part in text] == []
        assert trace["redacted"]["name"] == 2 and trace["redacted"]["address"] == 1, trace["redacted"]
        replayed = subprocess.run(
            [sys.executable, str(TRACES), "replay", "--json"],
            cwd=tmp_path,
            env=plain_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert statuses(replayed) == ["PASS"], replayed.stdout
        for old in (tmp_path / "traces").iterdir():
            old.unlink()
