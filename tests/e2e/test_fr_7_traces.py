import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
TRACES = ROOT / "src" / "python" / "traces"
FR = "FR-7"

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
    print(f"added {qty} x {item} at {stock['price']} for {contact['note']} code 771204 at 05:42")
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
    return {
        **os.environ,
        "PYTHONPATH": f"{ROOT / 'src' / 'python'}:.",
        "TRACES_REDACT_NAMES": "Avery,Quinlan",
        "TRACES_KEY": "e2e-only-trace-key",
    }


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


def test_fr_7_a_run_leaves_one_trace_with_its_reads_calls_clock_and_frs(tmp_path: Path) -> None:
    trace = record(project(tmp_path))
    assert trace["format"] == "traces/1"
    assert trace["frs"] == {"FR-1": 1, "FR-2": 1}
    assert [r["source"] for r in trace["reads"]] == ["store", "crm"]
    assert [c["tool"] for c in trace["calls"]] == ["cart.add"]
    assert len(trace["clock"]) == 1
    assert trace["outcome"] == "ok"
    assert trace["result"]["qty"] == 2


def test_fr_7_no_planted_personal_detail_survives_and_plain_values_stay(tmp_path: Path) -> None:
    trace = record(project(tmp_path))
    text = json.dumps(trace)
    leaked = [kind for kind, value in PLANTED.items() if value.lower() in text.lower()]
    leaked += [part for part in ("Avery", "Quinlan", "1420 Pine") if part in text]
    assert leaked == []
    assert "$4.99" in text and "05:42" in text and "tofu" in text
    assert trace["inputs"]["customer_email"] == trace["calls"][0]["args"]["email"]
    run_id = "20261213T052643-checkout-coupons"
    assert record(tmp_path, item=run_id)["inputs"]["item"] == run_id


def test_fr_7_a_failed_run_still_leaves_its_trace(tmp_path: Path) -> None:
    trace = record(project(tmp_path), qty=9)
    assert trace["outcome"] == "fail"
    assert trace["error"].startswith("LookupError")
    assert trace["calls"] == []


def test_fr_7_unchanged_build_passes_without_running_a_side_effect(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp)
    record(tmp, qty=9)
    log = tmp / "side-effects.log"
    before = log.read_text(encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert done.returncode == 0
    assert statuses(done) == ["PASS", "PASS"]
    assert log.read_text(encoding="utf-8") == before


def test_fr_7_a_changed_call_fails_and_names_the_divergence(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp)
    shop = tmp / "shop.py"
    shop.write_text(shop.read_text(encoding="utf-8").replace('"qty": qty,', '"qty": qty + 1,', 1), encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert done.returncode == 1
    result = json.loads(done.stdout)["results"][0]
    assert result["status"] == "FAIL"
    assert result["reason"].startswith("call 1:")


def test_fr_7_a_version_bump_turns_only_that_frs_traces_to_re_record(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp, frs="FR-1")
    record(tmp, frs="FR-2")
    product = tmp / "PRODUCT.md"
    product.write_text(product.read_text(encoding="utf-8").replace("**Version:** 1", "**Version:** 2"), "utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert done.returncode == 0
    by_fr = {tuple(r["frs"]): r["status"] for r in json.loads(done.stdout)["results"]}
    assert by_fr == {("FR-1",): "RE-RECORD", ("FR-2",): "PASS"}


def test_fr_7_unknown_format_and_missing_command_are_not_replayable(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    trace = record(tmp)
    folder = tmp / "traces"
    (folder / "old.json").write_text(json.dumps({**trace, "format": "traces/0"}), encoding="utf-8")
    (folder / "gone.json").write_text(json.dumps({**trace, "command": "refund"}), encoding="utf-8")
    results = json.loads(traces(tmp, "replay", "--all", "--json").stdout)["results"]
    found = {r["name"]: r["status"] for r in results}
    assert found["old"] == "NOT-REPLAYABLE" and found["gone"] == "NOT-REPLAYABLE"


def test_fr_7_a_fixed_failure_is_changed_not_failed(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    record(tmp, qty=9)
    shop = tmp / "shop.py"
    shop.write_text(shop.read_text(encoding="utf-8").replace('stock["left"] < qty', "False"), encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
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
        name = run.get("name", path.stem)
        if "trace" in run:
            yield Mined(name, run["command"], run["label"], run["why"], frs, run["trace"])
        else:
            yield {"name": name, "command": run["command"], "polarity": run["label"], "why": run["why"],
                   "frs": frs, "why_not": run["why_not"]}
"""


def test_fr_7_mining_lists_every_past_run_once_with_reasons_and_redacts(tmp_path: Path) -> None:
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
    for twin in ("r4", "r5"):
        old[f"{twin}-{PLANTED['email']}"] = {**old["r3"], "why": f"ended ok for {PLANTED['name']}"}
    for name, run in old.items():
        (past / f"{name}.json").write_text(json.dumps(run), encoding="utf-8")
    (tmp / "miner.py").write_text(MINER, encoding="utf-8")
    done = traces(tmp, "mine", "past", "--adapter", "miner:adapt", "--out", "mined")
    assert done.returncode == 0, done.stderr
    mined = sorted((tmp / "mined").glob("*.json"))
    assert [p.stem.split("-", 1)[1] for p in mined][:3] == ["r1", "r2", "r3"] and len(mined) == 5
    text = "".join(p.read_text(encoding="utf-8") for p in mined)
    assert [v for v in (PLANTED["email"], "Avery", "Quinlan") if v in text] == []
    replayed = json.loads(traces(tmp, "replay", "mined", "--all", "--json").stdout)
    assert [r["reason"] for r in replayed["results"]].count("the run kept no screens") == 4
    assert replayed["counts"] == {"PASS": 1, "FAIL": 0, "RE-RECORD": 0, "CHANGED": 0, "NOT-REPLAYABLE": 4}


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


def test_fr_7_names_learned_from_a_record_and_redacted_ids_still_replay(tmp_path: Path) -> None:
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
        [sys.executable, str(TRACES), "replay", "--all", "--json"],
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


def test_fr_7_late_learned_names_and_sentence_addresses_keep_one_placeholder(tmp_path: Path) -> None:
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
        assert [part for part in ("Marisol", "Fujimori", "8653") if part in text] == []
        assert trace["inputs"]["customer"] == "cust-4471"
        assert trace["redacted"]["name"] == 2 and trace["redacted"]["address"] == 1, trace["redacted"]
        replayed = subprocess.run(
            [sys.executable, str(TRACES), "replay", "--all", "--json"],
            cwd=tmp_path,
            env=plain_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert statuses(replayed) == ["PASS"], replayed.stdout
        for old in (tmp_path / "traces").iterdir():
            old.unlink()


LEAKS = [
    ("Your verification code is 569158.", "569158"),
    ("569158 is your verification code", "569158"),
    ("Use PIN 4417.", "4417"),
    ("call 2065550142 today", "2065550142"),
    ("or +44 20 7946 0958 abroad", "7946 0958"),
    ("ship to 1420 pine street now", "1420 pine"),
    ("1420 Pine Street, Seattle, WA 98101.", "98101"),
    ("aws " + "/".join(["wJalrXUtnFEMI", "K7MDENG", "bPxRfiCYEXAMPLEKEY"]) + " here", "wJalrXUtnFEMI"),
    ("slack " + "-".join(["xoxb", "1234567890", "1234567890123", "AbCdEfGhIjKl"]), "1234567890123"),
    ("Your verification code is 482-913", "482-913"),
    ("482913 is your Microsoft account security code", "482913"),
    ("Enter 482913 to verify your account", "482913"),
    ("Use 7731 as your door PIN", "7731"),
    ("Your code: 4 8 2 9 1 3", "4 8 2 9 1 3"),
    ("Phone:206-555-0142", "555-0142"),
    ("tel:2065550142", "2065550142"),
    ("contacts/2065550142", "2065550142"),
    ("call 0044 20 7946 0958", "7946"),
    ("call 020 7946 0958", "7946"),
    ("ship to 1420 Pine Street Seattle WA 98101", "1420 Pine"),
    ("Deliver to 742 Evergreen Terrace Springfield", "742 Evergreen"),
    ("220 Elm Street\nSpringfield, IL 62704", "220 Elm"),
    ("deliver to 55 oak st apt 4, portland or 97201", "55 oak"),
    ("34786 harbor ln #441 wa 98402", "34786 harbor"),
    ("1200 Broadway, Seattle, WA 98122", "1200 Broadway"),
    ("PO Box 4821, Tacoma WA", "4821"),
    ("password: Tr0ub4dor&3", "Tr0ub4dor"),
    ("token " + "-".join(["glpat", "x8Kq_2mZpL", "9vRtYw3nB"]), "9vRtYw3nB"),
    ("key " + "_".join(["sk", "live", "51HxYzAbCdEfGh1234"]), "51HxYzAbCdEfGh1234"),
    ("GET /contacts?email=avery.q%40example.org", "avery.q"),
    ("amex 3483-646342-06974", "646342"),
    ("text 07700 900123", "900123"),
    ("call 206/555-0144", "555-0144"),
    ("your code is 48 29 13", "48 29 13"),
    ("hook https://hooks.slack.com/services/" + "/".join(["T0A1B2C3D", "B0A1B2C3D", "q8Zr2mXy4LpK0vNs"]), "q8Zr2mXy"),
    ("store " + "shpat" + "_0f9e8d7c6b5a49382716f5e4d3c2b1a0", "0f9e8d7c6b5a"),
    ("88 Larch Pl\nAustin, TX 78745", "88 Larch"),
    ("meet at 1200 elm dr please", "1200 elm"),
]
KEPT = [
    "buy 12 Pack Dr Pepper and 2 Kirkland Trail Mix",
    "12 eggs at $12.99, ready 12:30",
    "epoch 1765600000",
    "Starbucks 2 Pike Place",
    "4 Pack Froot Loop",
    "epoch ms 1765600000004",
    "promo code SAVE10 applied",
    "Error code 4041 from api",
    "status code 2001",
    "USPS 9400 1000 0000 0000 0000 00",
]
KEPT_RECORDS = [
    {"status_code": 200, "body": "ok"},
    {"usage": {"input_tokens": 1532, "output_tokens": 210}, "max_tokens": 1024},
    {"currency_code": "USD", "price": "12.99 USD"},
    {"country_code": "US", "label": "Made in US"},
    {"cell": "B2", "range": "A1:B2"},
    {"package_manager": "bun", "cmd": "bun test"},
    {"parent": "work", "path": "work/traces/x.json"},
    {"user": "bot", "msg": "bot said hi"},
    {"name": "Trader Joe's", "phone": "", "note": "Trader Joe's Trail Mix"},
    {"auth": "ok", "pin": 1, "sessions": 4},
]
NAMED_RECORDS = [
    ({"recipients": ["Kwame Mensah", "Ana Lima"]}, ["Kwame", "Lima"]),
    ({"passengers": [{"first": "Kwame", "last": "Mensah"}]}, ["Kwame", "Mensah"]),
    ({"customer": {"name": "Kwame Mensah", "tier": "gold"}}, ["Mensah"]),
    (
        {"shipToName": "Kwame Mensah", "doctor_name": "Priya Raman", "tenant": "Esme Haddad"},
        ["Mensah", "Raman", "Haddad"],
    ),
    (
        {"cvv": "123", "card_exp": "12/27", "signingKey": "Zr8kqLm2", "pwd": "hunter2!"},
        ["123", "12/27", "Zr8kqLm2", "hunter2"],
    ),
    ({"ssn": "123-45-6789", "dob": "1988-04-12"}, ["6789", "1988-04-12"]),
    (
        {"name": "Kwame Mensah", "email": "k@x.org", "notes": ["Kwame: late", "Dear Mensah:", "re:Kwame", "Kwame_M"]},
        ["Kwame", "Mensah"],
    ),
    ({"driver": {"name": "Kwame Mensah", "rating": 4.9}}, ["Kwame", "Mensah"]),
    ({"children": ["Ana Lima"], "people": ["Rui Costa"], "names": ["Esme Haddad"]}, ["Ana", "Lima", "Rui", "Haddad"]),
    ({"real_name": "Kwame Mensah", "profile": {"display_name": "Kwame"}}, ["Kwame", "Mensah"]),
    ({"drivers_license": "WDLJ2BY0LPQQ", "passport_number": "P38009402"}, ["WDLJ2BY0LPQQ", "P38009402"]),
    ({"headers": [{"name": "From", "value": "Kwame Mensah <k@x.org>"}]}, ["Kwame", "Mensah"]),
    ({"zip": "98105", "pin": "4417", "note": "zip 98105, pin 4417"}, ["98105", "4417"]),
]


def test_fr_7_redaction_covers_common_shapes_and_keeps_plain_values() -> None:
    sys.path.insert(0, str(ROOT / "src" / "python"))
    from traces.redact import Json, Redactor

    leaked = [secret for text, secret in LEAKS if secret in str(Redactor(names=[]).text(text))]
    assert leaked == []
    assert [text for text in KEPT if Redactor(names=[]).text(text) != text] == []
    record: dict[str, Json] = {
        "customer_name": "Avery Quinlan",
        "contactName": "Li Wu",
        "accessToken": "tok-81fa",
        "X-Api-Key": "key-7c2d",
        "userPassword": "plum-tree",
        "customer": "12",
        "note": "Hi Avery, Li and Wu said 12 eggs at $12.99",
    }
    redacted = json.dumps(Redactor(names=[]).value(record))
    assert [v for v in ("Avery", "Quinlan", "Li ", "Wu ", "tok-81fa", "key-7c2d", "plum-tree") if v in redacted] == []
    assert "$12.99" in redacted and '"customer": "12"' in redacted
    mail = json.dumps(Redactor(names=[]).value({"to": "Mary-Kate O'Neil", "subject": "hi", "body": "Dear Mary-Kate"}))
    assert "Mary" not in mail and "Neil" not in mail
    assert [r for r in KEPT_RECORDS if Redactor(names=[]).value(cast(Json, r)) != r] == []
    for named, secrets in NAMED_RECORDS:
        shown = json.dumps(Redactor(names=[]).value(cast(Json, named)))
        assert [v for v in secrets if v in shown] == [], shown
    assert "David" not in str(Redactor(names=["David"]).text("Morning, David: 3 items"))
    shared = Redactor(names=[])
    shared.value(cast(Json, {"customers": [{"name": "Ana Lima"}, {"name": "Rui Lima"}]}))
    assert shared.text("Hi Ana") != shared.text("Hi Rui")
    cased = Redactor(names=[])
    once = json.dumps(cased.value(cast(Json, {"email": "Avery.Q@Example.org"})))
    assert cased.text("write to AVERY.Q@EXAMPLE.ORG") == "write to <email-1>" and "<email-1>" in once
    slugs = Redactor(names=["Kwame Mensah"])
    assert [
        w for w in ("kwame", "mensah", "4821", "maple") if w in slugs.label("run-kwame-mensah-ship-to-4821-maple-ave")
    ] == []


def test_fr_7_redaction_time_grows_about_linearly_with_learned_people() -> None:
    sys.path.insert(0, str(ROOT / "src" / "python"))
    from traces.redact import Json, Redactor

    def cost(people: int) -> float:
        redactor = Redactor(names=[])
        start = time.perf_counter()
        for i in range(people):
            tag = "".join(chr(97 + int(d)) for d in str(i))
            record: dict[str, Json] = {
                "name": f"Kwame{tag} Mensah{tag}",
                "email": f"u{i}@example.org",
                "note": "Trail Mix " * 5,
            }
            redactor.value(record)
            redactor.text(f"Hi Kwame{tag}, your order of Trail Mix shipped")
        return time.perf_counter() - start

    small, large = cost(200), cost(800)
    assert large < max(small, 0.05) * 12


EDGES = """
import sys
from traces import Recorder


def constmail(rec: Recorder, customer_email: str) -> str:
    rec.call("mail.send", {"to": customer_email, "cc": "support@shop.example"}, lambda: {"ok": True})
    print("questions? support@shop.example")
    return "sent"


def slow() -> object:
    raise TimeoutError("gateway slow")


def timeout(rec: Recorder) -> str:
    try:
        rec.call("pay.charge", {"amount": "$5.00"}, slow)
    except TimeoutError:
        rec.call("pay.retry", {"amount": "$5.00"}, lambda: {"ok": True})
    return "paid"


def down() -> object:
    raise ConnectionError("api down")


def readfail(rec: Recorder) -> str:
    return str(rec.read("api", "stock/tofu", down))


def fallback(rec: Recorder) -> str:
    try:
        return str(rec.read("api", "stock/tofu", down))
    except ConnectionError:
        return str(rec.read("cache", "stock/tofu", lambda: 3))


def quit(rec: Recorder) -> str:
    print("giving up")
    sys.exit(2)
"""

EDGE_PRODUCT = """# Edges

### FR-1: Edges

#### Notes

Some notes.

- **Version:** 1
"""


def edge_project(tmp: Path) -> Path:
    commands = "".join(
        f'{name} = "edges:{name}"\n' for name in ("constmail", "timeout", "readfail", "fallback", "quit")
    )
    (tmp / "pyproject.toml").write_text(
        f'[project]\nname = "edges"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        f"[tool.traces.commands]\n{commands}",
        encoding="utf-8",
    )
    (tmp / "edges.py").write_text(EDGES, encoding="utf-8")
    (tmp / "PRODUCT.md").write_text(EDGE_PRODUCT, encoding="utf-8")
    return tmp


def run_edge(tmp: Path, name: str, inputs: str = "{}", frs: str = "['FR-1']") -> subprocess.CompletedProcess[str]:
    script = f"import edges\nfrom traces import run\no, p = run({name!r}, edges.{name}, {inputs}, frs={frs})\n"
    script += "print('VALUE', o.value)\nprint(p)\n"
    return subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env(), capture_output=True, text=True)


def test_fr_7_unchanged_build_replays_constants_caught_errors_failed_reads_and_exits(tmp_path: Path) -> None:
    tmp = edge_project(tmp_path)
    shown = run_edge(tmp, "constmail", "{'customer_email': 'avery.q@example.org'}")
    assert "questions? support@shop.example" in shown.stdout and "VALUE sent" in shown.stdout
    for name in ("timeout", "readfail", "fallback"):
        run_edge(tmp, name)
    assert run_edge(tmp, "quit").returncode == 2
    assert len(list((tmp / "traces").iterdir())) == 5
    done = traces(tmp, "replay", "--all", "--json")
    assert statuses(done) == ["PASS"] * 5, done.stdout
    refused = run_edge(tmp, "timeout", frs="['FR-9']")
    assert refused.returncode != 0 and "FR-9 not in PRODUCT.md" in refused.stderr


def test_fr_7_corrupt_bodies_nested_versions_and_negative_regressions(tmp_path: Path) -> None:
    tmp = edge_project(tmp_path)
    run_edge(tmp, "readfail")
    path = next((tmp / "traces").iterdir())
    trace = json.loads(path.read_text(encoding="utf-8"))
    (tmp / "traces" / "broken.json").write_text(json.dumps({**trace, "reads": ["oops"]}), encoding="utf-8")
    edges = tmp / "edges.py"
    edges.write_text(
        EDGES.replace(
            'rec.read("api", "stock/tofu", down))\n\n\ndef fallback',
            'rec.read("api", "stock/tofuu", down))\n\n\ndef fallback',
        ),
        encoding="utf-8",
    )
    done = traces(tmp, "replay", "--all", "--json")
    assert statuses(done) == ["FAIL", "NOT-REPLAYABLE"], done.stdout
    assert done.returncode == 1
    edges.write_text(EDGES, encoding="utf-8")
    product = tmp / "PRODUCT.md"
    product.write_text(EDGE_PRODUCT.replace("**Version:** 1", "**Version:** 2"), encoding="utf-8")
    assert statuses(traces(tmp, "replay", "--all", "--json"))[0] == "RE-RECORD"


WIRE = """
from traces import Recorder

SUPPORT = "help@shop.example"
HOUSE_CARD = "4111 1111 1111 1111"


def mail(rec: Recorder) -> str:
    c = rec.read("crm", "contacts/k1", lambda: {"name": "Kwame Mensah", "email": "kwame.m@example.net"})
    rec.call("mail.send", {"to": c["email"], "subject": "Order"}, lambda: {"ok": True})
    return "sent"


def charge(rec: Recorder) -> str:
    p = rec.read("crm", "customers/c1", lambda: {"card": "4539 1488 0343 6467"})
    rec.call("pay.charge", {"card": p["card"], "amount": "$12.99"}, lambda: {"ok": True})
    return "charged"


def fetch(rec: Recorder) -> str:
    vault = {"accessToken": "tok" + "A_9f8e7d6c5b4a", "refreshToken": "tok" + "R_1a2b3c4d5e6f"}
    cfg = rec.read("vault", "cfg", lambda: vault)
    rec.call("http.get", {"headers": {"Authorization": f"Bearer {cfg['accessToken']}"}}, lambda: {"ok": True})
    return "fetched"


def model(rec: Recorder) -> str:
    r = rec.call("model.complete", {"max_tokens": 512}, lambda: {"usage": {"input_tokens": 1532, "output_tokens": 210}})
    s = rec.call("http.post", {"url": "https://api.example.com/cart"}, lambda: {"status_code": 200})
    ev = rec.read("api", "events/last", lambda: {"ts_ms": "1765600000001"})
    if s["status_code"] != 200:
        raise RuntimeError("cart refused")
    print(f"used {r['usage']['input_tokens'] + r['usage']['output_tokens']} tokens, {int(ev['ts_ms']) % 1000} ms")
    return "ok"


def ship(rec: Recorder) -> str:
    o = rec.read("store", "orders/o-17", lambda: {"ok": False})
    if not o["ok"]:
        raise LookupError("order not found")
    when = rec.now()
    rec.call("ship.create", {"at": when.isoformat()}, lambda: {"ok": True})
    return "shipped"


def bulk(rec: Recorder) -> int:
    for i in range(1200):
        tag = "".join(chr(97 + int(d)) for d in str(i))
        who = rec.read("crm", f"contacts/{i}", lambda tag=tag, i=i: {"name": f"Kwame{tag} M", "email": f"u{i}@x.org"})
        rec.call("mail.send", {"to": who["email"], "body": f"Hi {who['name'].split()[0]}"}, lambda: {"ok": True})
    return 1200
"""
WIRED = ("mail", "charge", "fetch", "model", "ship", "bulk")


def wire_project(tmp: Path) -> Path:
    commands = "".join(f'{name} = "wire:{name}"\n' for name in WIRED)
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "wire"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        f"[tool.traces.commands]\n{commands}",
        encoding="utf-8",
    )
    (tmp / "wire.py").write_text(WIRE, encoding="utf-8")
    for name in WIRED:
        script = f"import wire\nfrom traces import run\nrun({name!r}, wire.{name}, {{}})\n"
        subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env(), capture_output=True, text=True, check=False)
    return tmp


def by_command(done: subprocess.CompletedProcess[str]) -> dict[str, str]:
    return {r["command"]: r["status"] for r in json.loads(done.stdout)["results"]}


def test_fr_7_a_new_value_in_place_of_a_personal_one_fails_and_plain_numbers_replay(tmp_path: Path) -> None:
    tmp = wire_project(tmp_path)
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp / "traces").iterdir())
    assert "1532" in text and '"status_code": 200' in text and "1765600000001" in text
    assert by_command(traces(tmp, "replay", "--all", "--json")) == dict.fromkeys(WIRED, "PASS")
    wire = tmp / "wire.py"
    wire.write_text(
        WIRE.replace('{"to": c["email"],', '{"to": SUPPORT,')
        .replace('{"card": p["card"],', '{"card": HOUSE_CARD,')
        .replace("f\"Bearer {cfg['accessToken']}\"", "f\"Token {cfg['refreshToken']}\"")
        .replace('    if not o["ok"]:', "    if False:"),
        encoding="utf-8",
    )
    got = by_command(traces(tmp, "replay", "--all", "--json"))
    assert got == {**dict.fromkeys(WIRED, "PASS"), "mail": "FAIL", "charge": "FAIL", "fetch": "FAIL", "ship": "CHANGED"}


def test_fr_7_damaged_entries_are_not_replayable(tmp_path: Path) -> None:
    tmp = wire_project(tmp_path)
    path = next(p for p in (tmp / "traces").iterdir() if '"command": "mail"' in p.read_text(encoding="utf-8"))
    trace = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()
    damage: list[tuple[str, Any]] = [
        ("reads", [{}]),
        ("calls", [{"args": {}, "result": {}}]),
        ("reads", [{"source": "crm", "key": "k"}]),
        ("frs", ["FR-1"]),
        ("calls", [{"tool": "t", "args": "x", "result": {}}]),
        ("clock", [{}]),
    ]
    for index, (field, broken) in enumerate(damage):
        (tmp / "traces" / f"broken-{index}.json").write_text(json.dumps({**trace, field: broken}), encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    results = json.loads(done.stdout)["results"]
    assert sorted(r["status"] for r in results if r["command"] == "mail") == ["NOT-REPLAYABLE"] * len(damage)
    assert done.returncode == 0


def test_fr_7_mining_again_into_the_same_folder_keeps_one_case_per_run(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    past = tmp / "past"
    past.mkdir()
    run = {"command": "order", "label": "positive", "why": "ended ok", "frs": ["FR-1"], "why_not": "no screens"}
    (tmp / "miner.py").write_text(MINER, encoding="utf-8")
    for name in ("2026-11-03-mail", "2026-11-02-mail"):
        (past / f"{name}.json").write_text(json.dumps(run), encoding="utf-8")
        assert traces(tmp, "mine", "past", "--adapter", "miner:adapt", "--out", "mined").returncode == 0
    assert len(list((tmp / "mined").glob("*.json"))) == 2


JUDGED = """
import os
import typer
from traces import Recorder

MUT = os.environ.get("MUT", "")


class HttpErr(Exception):
    def __init__(self, status: int, url: str) -> None:
        super().__init__(f"{status} {url}")
        self.status = status


def ship(rec: Recorder) -> str:
    person = {"name": "Dana Whitfield", "line1": "4821 Maple Ave", "city": "Seattle", "zip": "98105"}
    r = rec.read("crm", "c7", lambda: person)
    city = "Portland" if MUT == "city" else r["city"]
    rec.call("courier.book", {"ship_to": {"name": r["name"], "address": f"{r['line1']}, {city} {r['zip']}"}}, lambda: 1)
    return "booked"


def household(rec: Recorder) -> str:
    people = [{"name": "Dana Whitfield"}, {"name": "Kwame Whitfield"}, {"name": "Dana Okafor"}]
    r = rec.read("crm", "household", lambda: {"customers": people})
    who = r["customers"][{"other": 1, "third": 2}.get(MUT, 0)]
    rec.call("sms.send", {"name": who["name"], "body": f"Hi {who['name']}, it is ready"}, lambda: 1)
    return "sent"


def vaultkey(rec: Recorder) -> str:
    token = "ghp" + "_xYXpVSc2zgzXL0iJ4cesrBObfHQAzH42j9bC"
    v = rec.read("vault", "env", lambda: {"env": f"GITHUB_TOKEN={token}"})
    rec.call("llm.complete", {"headers": {"X-Api-Key": v["env"]}}, lambda: 1)
    return "asked"


def display(rec: Recorder) -> str:
    a = rec.read("cal", "attendees", lambda: {"attendees": [{"displayName": "Isabella Lindqvist"}]})
    first = a["attendees"][0]["displayName"].split()[0]
    rec.call("mail.send", {"body": f"Hi {first}, see you"}, lambda: 1)
    return "mailed"


def retry(rec: Recorder) -> int:
    try:
        rec.call("api.post", {"x": 1}, lambda: (_ for _ in ()).throw(HttpErr(503, "https://api.example/x")))
    except HttpErr as error:
        return error.status
    return 0


def leave(rec: Recorder) -> str:
    rec.read("store", "slots", lambda: [])
    raise typer.Exit(3)


def deep(rec: Recorder) -> object:
    rec.read("s", "k", lambda: 1)
    top: dict[str, object] = {}
    cur = top
    for _ in range(1500):
        cur["a"] = {}
        cur = cur["a"]
    return top
"""
JUDGED_NAMES = ("ship", "household", "vaultkey", "display", "retry", "leave", "deep")
JUDGED_PRODUCT = """# Judged

## FR-1: Ship

- **Version**: 1
"""


def judged_project(tmp: Path) -> Path:
    commands = "".join(f'{name} = "judged:{name}"\n' for name in JUDGED_NAMES)
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "judged"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\nproduct = "PRODUCT.md"\n\n'
        f"[tool.traces.commands]\n{commands}",
        encoding="utf-8",
    )
    (tmp / "PRODUCT.md").write_text(JUDGED_PRODUCT, encoding="utf-8")
    (tmp / "judged.py").write_text(JUDGED, encoding="utf-8")
    for name in JUDGED_NAMES:
        script = f"import judged\nfrom traces import run\nrun({name!r}, judged.{name}, {{}}, frs=['FR-1'])\n"
        subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env(), capture_output=True, text=True, check=False)
    return tmp


def mutated(tmp: Path, mut: str) -> dict[str, str]:
    done = subprocess.run(
        [sys.executable, str(TRACES), "replay", "--all", "--json"],
        cwd=tmp,
        env={**env(), "MUT": mut},
        capture_output=True,
        text=True,
        check=False,
    )
    return by_command(done)


def test_fr_7_composed_values_shared_surnames_keys_exits_and_errors_replay_and_swaps_fail(tmp_path: Path) -> None:
    tmp = judged_project(tmp_path)
    files = list((tmp / "traces").iterdir())
    assert len(files) == len(JUDGED_NAMES)
    text = "".join(p.read_text(encoding="utf-8") for p in files)
    for kept_out in ("Whitfield", "Okafor", "98105", "Isabella", "xYXpVSc2"):
        assert kept_out not in text
    leave = json.loads(next(p for p in files if '"command": "leave"' in p.read_text(encoding="utf-8")).read_text())
    assert leave["outcome"] == "fail"
    assert mutated(tmp, "") == dict.fromkeys(JUDGED_NAMES, "PASS")
    assert mutated(tmp, "city") == {**dict.fromkeys(JUDGED_NAMES, "PASS"), "ship": "FAIL"}
    for mut in ("other", "third"):
        assert mutated(tmp, mut) == {**dict.fromkeys(JUDGED_NAMES, "PASS"), "household": "FAIL"}
    (tmp / "PRODUCT.md").write_text(JUDGED_PRODUCT.replace("**Version**: 1", "**Version**: v2"), encoding="utf-8")
    assert mutated(tmp, "") == dict.fromkeys(JUDGED_NAMES, "RE-RECORD")


def test_fr_7_a_build_that_cannot_import_fails(tmp_path: Path) -> None:
    tmp = judged_project(tmp_path)
    (tmp / "judged.py").write_text("import nonexistent_dependency\n" + JUDGED, encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert set(by_command(done).values()) == {"FAIL"} and done.returncode == 1
    (tmp / "judged.py").write_text(JUDGED + "\ndef broken(:\n", encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert set(by_command(done).values()) == {"FAIL"} and done.returncode == 1


def test_fr_7_more_damaged_bodies_are_not_replayable(tmp_path: Path) -> None:
    tmp = judged_project(tmp_path)
    path = next(p for p in (tmp / "traces").iterdir() if '"command": "ship"' in p.read_text(encoding="utf-8"))
    source = path.read_text(encoding="utf-8")
    trace = json.loads(source)
    path.unlink()
    read = trace["reads"][0]
    damage: list[str] = [
        json.dumps({k: v for k, v in trace.items() if k != "inputs"}),
        json.dumps({k: v for k, v in trace.items() if k != "reads"}),
        json.dumps({**trace, "reads": [{**read, "error": "OSError: x"}]}),
        json.dumps({**trace, "reads": [{**read, "value": None, "error": 5}]}),
        json.dumps({**trace, "frs": {"orders": 1}}),
        json.dumps({**trace, "frs": {"FR-1": "one"}}),
        json.dumps({**trace, "outcome": "fail"}),
        json.dumps({**trace, "redacted": "x"}),
        json.dumps({**trace, "started": 5}),
        source.replace('"reads": [', '"reads": [{"source": "s", "key": "k", "value": NaN}, ', 1),
        source.replace('"inputs": {}', '"inputs": ' + '{"a": ' * 3000 + "1" + "}" * 3000, 1),
    ]
    for index, body in enumerate(damage):
        (tmp / "traces" / f"broken-{index}.json").write_text(body, encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    results = [r for r in json.loads(done.stdout)["results"] if r["name"].startswith("broken-")]
    assert sorted(r["status"] for r in results) == ["NOT-REPLAYABLE"] * len(damage), done.stdout
    assert done.returncode == 0


FOURTH = """
import os
from traces import Recorder

MUT = os.environ.get("MUT", "")
SUPPORT_EMAIL = "sales@shop-example.com" if MUT == "email" else "help@shop-example.com"
SUPPORT_PHONE = "+1 425 555 0100" if MUT == "phone" else "+1 425 555 0199"


def notify(rec: Recorder) -> str:
    c = rec.read("crm", "c1", lambda: {"visitor_name": "Hana Sato", "phone": "(206) 555-0143"})
    body = f"Visitor {c['visitor_name']} at {c['phone']}"
    rec.call("sms.send", {"to": SUPPORT_PHONE, "cc": SUPPORT_EMAIL, "body": body}, lambda: 1)
    return "sent"


def pantry(rec: Recorder) -> str:
    c = rec.read("crm", "c2", lambda: {"guardian": "Grace Brown"})
    item = rec.read("store", "item", lambda: {"title": "Brown Rice"})
    rec.call("cart.add", {"for": c["guardian"], "item": item["title"]}, lambda: 1)
    return "added"


def refund(rec: Recorder) -> str:
    if MUT == "early":
        raise ValueError("refund service unavailable")
    c = rec.read("crm", "c3", lambda: {"email": "ana.lima@example.org"})
    rec.call("pay.refund", {"email": c["email"]}, lambda: (_ for _ in ()).throw(ValueError("card declined")))
    return "refunded"


def skip(rec: Recorder) -> str:
    a = rec.read("crm", "c4", lambda: {"note": "Unit 5/12 Smith Street, Fitzroy VIC 3065"})
    fail = ValueError(f"no delivery to {a['note']} today")
    try:
        rec.call("courier.book", {"n": 1}, lambda: (_ for _ in ()).throw(fail))
    except ValueError as error:
        return f"skipped: {error}"
    return "booked"


def inbox(rec: Recorder) -> str:
    who = rec.read("crm", "c5", lambda: {"email": "kai.oconnor+shop@example.org"})
    rec.read("mail", f"latest?to={who['email']}", lambda: {"n": 0})
    return "checked"
"""
FOURTH_NAMES = ("notify", "pantry", "refund", "skip", "inbox")


def fourth_project(tmp: Path) -> Path:
    commands = "".join(f'{name} = "fourth:{name}"\n' for name in FOURTH_NAMES)
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "fourth"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        f"[tool.traces.commands]\n{commands}",
        encoding="utf-8",
    )
    (tmp / "fourth.py").write_text(FOURTH, encoding="utf-8")
    for name in FOURTH_NAMES:
        script = f"import fourth\nfrom traces import run\nrun({name!r}, fourth.{name}, {{}})\n"
        subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env(), capture_output=True, text=True, check=False)
    return tmp


def test_fr_7_a_changed_constant_fails_and_a_shared_word_still_replays(tmp_path: Path) -> None:
    tmp = fourth_project(tmp_path)
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp / "traces").iterdir())
    for kept_out in ("Hana", "Sato", "555-0143", "Grace", "help@shop", "555 0199"):
        assert kept_out not in text
    assert mutated(tmp, "") == dict.fromkeys(FOURTH_NAMES, "PASS")
    for mut in ("email", "phone"):
        assert mutated(tmp, mut) == {**dict.fromkeys(FOURTH_NAMES, "PASS"), "notify": "FAIL"}
    assert mutated(tmp, "early") == {**dict.fromkeys(FOURTH_NAMES, "PASS"), "refund": "FAIL"}
    assert "kai.oconnor" not in text and "Smith" not in text and "3065" not in text


def test_fr_7_fourth_judge_shapes_are_redacted_and_plain_values_stay() -> None:
    from traces.redact import Json, Redactor

    def shown(value: object) -> str:
        return json.dumps(Redactor(names=[]).value(cast(Json, value)), ensure_ascii=False)

    record = {
        "visitor_name": "Hana Sato",
        "applicantName": "Omar Haddad",
        "receiverName": "Lena Vogel",
        "guardian": "Paul Nguyen",
        "physician": "Ines Ruiz",
        "holderName": "Kai Moana",
        "billingName": "Rosa Diaz",
        "postal_code": "98101",
        "parts": {"num": "3168", "street": "Calloway Street"},
        "ssn": "123 45 6789",
        "card": 4111111111111111,
    }
    out = shown(record)
    for word in ("Hana", "Haddad", "Vogel", "Nguyen", "Ruiz", "Moana", "Diaz", "98101", "3168", "6789", "4111"):
        assert word not in out, out
    free = [
        "JP 03-6874-9364",
        "DE 030 40967794",
        "NL 06-97950396",
        "FR 06 24 27 60 56",
        "AU (02) 6157 0683",
        "BR (11) 91234-5678",
        "Your verification code is:\n\n482913",
        "<p>Your sign-in code</p><h1>739102</h1>",
        "Your code: 48-29-13",
        "SSN 123 45 6789 on file",
        "Lindellstra\u00dfe 23, 10372 Berlin",
        "12 Rue de Rivoli",
        "Calle Mayor 5, 28013 Madrid",
        "leave at 3168-49 Calloway Court, Portland, OR 84112",
        "postgres://admin:" + "hunter2pass@db.internal.example:5432/app",
    ]
    out = shown(free)
    for word in ("6874", "40967794", "97950396", "27 60", "6157", "91234", "482913", "739102", "48-29"):
        assert word not in out, out
    for word in ("6789", "Lindell", "Rivoli", "Mayor", "3168", "Calloway", "hunter2"):
        assert word not in out, out
    kept = [
        "HTTP 429 too many requests",
        "order 112-4829137-5530615 total $23.45 at 10:30",
        "charge ch_3N8fK2LkdIwHu7ix0abc1234",
        "event 7k2f9d0a1b3c5e6g8h0j2l4n6p",
        {"product_name": "Oat Milk", "brand_name": "Trader Joe", "city_name": "Seattle", "count": 1234567890123456},
    ]
    assert shown(kept) == json.dumps(kept, ensure_ascii=False)
    same = Redactor(names=[])
    assert len({same.text("+1 206 555 0143"), same.text("(206) 555-0143"), same.text("206.555.0143")}) == 1
    learned = Redactor(names=["Jos\u00e9 Whitfield"])
    forms = learned.text("jos\u00e9 whitfield, J. Whitfield and Jose\u0301 called")
    assert "whitfield" not in forms.lower() and "jos" not in forms.lower() and forms.count("<name-") == 5, forms
    query = Redactor(names=["Dana Whitfield"]).text("https://crm.example/search?q=Dana+Whitfield&page=2")
    assert "Dana" not in query and "page=2" in query


def test_fr_7_report_counts_unreadable_files_and_trace_data_cannot_import(tmp_path: Path) -> None:
    tmp = judged_project(tmp_path)
    folder = tmp / "traces"
    (folder / "notes.json").write_text("not json", encoding="utf-8")
    path = next(p for p in folder.iterdir() if '"command": "retry"' in p.read_text(encoding="utf-8"))
    trace = json.loads(path.read_text(encoding="utf-8"))
    (folder / "typed.json").write_text(json.dumps({**trace, "stdout": 5}), encoding="utf-8")
    first = traces(tmp, "report").stdout.splitlines()[0]
    assert "replayable=7 not-replayable=2" in first, first
    (folder / "notes.json").unlink()
    (folder / "typed.json").unlink()
    (tmp / "planted.py").write_text("open('imported.flag', 'w').write('x')\nclass HttpErr(Exception): ...\n")
    calls = [{**call, "error_class": "planted:HttpErr"} for call in trace["calls"]]
    path.write_text(json.dumps({**trace, "calls": calls}), encoding="utf-8")
    traces(tmp, "replay", "--all", "--json")
    assert not (tmp / "imported.flag").exists()


def test_fr_7_a_build_that_exits_at_import_fails_and_a_bad_mine_keeps_old_cases(tmp_path: Path) -> None:
    tmp = judged_project(tmp_path)
    (tmp / "judged.py").write_text("import sys\nsys.exit(2)\n" + JUDGED, encoding="utf-8")
    done = traces(tmp, "replay", "--all", "--json")
    assert set(by_command(done).values()) == {"FAIL"} and done.returncode == 1
    (tmp_path / "shop").mkdir()
    shop = project(tmp_path / "shop")
    past = shop / "past"
    past.mkdir()
    (shop / "miner.py").write_text(MINER, encoding="utf-8")
    run = {"command": "order", "label": "positive", "why": "ended ok", "frs": ["FR-1"], "why_not": "no screens"}
    (past / "2026-11-02-mail.json").write_text(json.dumps(run), encoding="utf-8")
    assert traces(shop, "mine", "past", "--adapter", "miner:adapt", "--out", "mined").returncode == 0
    before = sorted(p.name for p in (shop / "mined").glob("*.json"))
    (past / "2026-11-02-mail.json").write_text(json.dumps({**run, "name": "same"}), encoding="utf-8")
    (past / "2026-11-03-mail.json").write_text(json.dumps({**run, "name": "same"}), encoding="utf-8")
    assert traces(shop, "mine", "past", "--adapter", "miner:adapt", "--out", "mined").returncode != 0
    assert sorted(p.name for p in (shop / "mined").glob("*.json")) == before


def test_fr_7_fifth_judge_shapes_are_redacted_and_plain_values_stay() -> None:
    from traces.redact import Json, Redactor

    def shown(value: object, names: list[str] | None = None) -> str:
        return json.dumps(Redactor(names=names or []).value(cast(Json, value)), ensure_ascii=False)

    people = [
        "\u015eebnem \u017dilinskas",
        "\u0141ukasz Wr\u00f3bel",
        "\u0110or\u0111e \u010coli\u0107",
        "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432",
    ]
    for person in people:
        out = shown({"customer": {"name": person, "email": "p@example.org"}})
        assert [w for w in person.split() if w in out] == [], out
    free = [
        "We sent a verification code to dana@example.org. Code: 482913",
        "OTP sent to dana.w@example.org is 771204",
        "Ihr Best\u00e4tigungscode lautet 131261",
        "482913 est votre code de v\u00e9rification",
        "Tu c\u00f3digo de Instagram es 482 913",
        "\u8a8d\u8a3c\u30b3\u30fc\u30c9: 482913",
        "Your 2FA token: 482913",
        "Your login code: K7Q-2MX",
        "7-9-7 Shimo-Ochiai, Shinjuku-ku, Tokyo 161-0033",
        "ul. Marsza\u0142kowska 84, 00-514 Warszawa",
        "221B Baker Street, London NW1 6XE",
        "card at 12 Rua Augusta, S\u00e3o Paulo - SP, 01743-755 today",
        "card 4111111111111111 exp 12/27 cvv 123",
        "IBAN GB29 NWBK 6016 1331 9268 19",
        "routing number 021000021, account number 000123456789",
        "passport no. X12345678, DOB: 1990-04-12, born 12 April 1990",
        "NI number AB 12 34 56 C, SIN 046 454 286, call 8 (495) 123-45-67",
    ]
    out = shown(free)
    for word in ("482", "771204", "131261", "K7Q", "Ochiai", "0033", "Marsza", "Baker", "6XE", "Augusta", "01743"):
        assert word not in out, out
    for word in ("12/27", "cvv 123", "NWBK", "021000021", "000123456789", "X12345678", "1990", "AB 12", "046", "495"):
        assert word not in out, out
    assert "6XE" not in shown(
        {"exp": "11/29", "note": "to 221B Baker Street, London NW1 6XE"}
    ) and "11/29" not in shown({"exp": "11/29"})
    kept = ["HTTP 429", "token count: 1532", "error code E1-234", "account status: active", "Gate B12. Room 4821."]
    assert shown(kept) == json.dumps(kept, ensure_ascii=False)
    listed = shown("hi Siobh\u00e1n \u00d3 Briain", ["Siobh\u00e1n \u00d3 Briain"])
    assert "Briain" not in listed and "\u00d3" not in listed, listed
    label = Redactor(names=[]).label("ok per log: Ana Lima (siobhan.lefevre@uni-example.ac.uk, (11) 90505-5684)")
    assert "siobhan" not in label and "90505" not in label, label


def test_fr_7_report_groups_reasons_that_differ_only_by_placeholder_number(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    past = tmp / "past"
    past.mkdir()
    (tmp / "miner.py").write_text(MINER, encoding="utf-8")
    for index, who in enumerate(("Ana Lima", "Rui Costa")):
        run = {
            "command": "order",
            "label": "negative",
            "why": f"failed for {'Lia Moreno, ' * index}{who}",
            "frs": ["FR-1"],
        }
        why_not = f"log only kept a screenshot of {who} cart"
        body = {**run, "why_not": why_not, "name": f"run-{index}"}
        (past / f"r{index}.json").write_text(json.dumps(body), encoding="utf-8")
    done = traces(tmp, "mine", "past", "--adapter", "miner:adapt", "--out", "mined")
    assert done.returncode == 0
    lines = [line for line in done.stdout.splitlines() if "screenshot" in line]
    assert len(lines) == 1 and lines[0].strip().startswith("2x"), done.stdout


SIXTH = """
import os
from traces import Recorder

MUT = os.environ.get("MUT", "")


def pay(rec: Recorder, card: str) -> str:
    rec.call("payments.charge", {"card_number": card, "amount": 9.99}, lambda: "ok")
    return "paid"


def quote(rec: Recorder) -> float:
    c = rec.read("crm", "c1", lambda: {"customer": "Wesley Price", "email": "wes@example.org"})
    items = rec.read("store", "items?page=1&per_page=50", lambda: {"items": [{"sku": "A1", "price": 4.99}], "page": 1})
    rec.call("mail.send", {"to": c["email"], "total": items["items"][0]["price"]}, lambda: 1)
    return items["items"][0]["price"]


def verify(rec: Recorder) -> str:
    code = rec.read("auth", "otp", lambda: "482913")
    if MUT == "reorder":
        typed = rec.read("ui", "typed", lambda: "482913")
        rec.call("sms.send", {"code": code}, lambda: 1)
    else:
        rec.call("sms.send", {"code": code}, lambda: 1)
        typed = rec.read("ui", "typed", lambda: "482913")
    return "ok" if typed == code else "wrong"


def stock(rec: Recorder) -> str:
    rec.read("store", "cart", lambda: {"sku": "A1"})
    if MUT != "skip":
        left = rec.read("store", "stock", lambda: 0)
        if left == 0:
            raise ValueError("out of stock")
    rec.call("payments.charge", {"amount": 4.99}, lambda: "ok")
    return "charged"
"""
SIXTH_NAMES = ("pay", "quote", "verify", "stock")


def sixth_project(tmp: Path) -> Path:
    commands = "".join(f'{name} = "sixth:{name}"\n' for name in SIXTH_NAMES)
    (tmp / "pyproject.toml").write_text(
        '[project]\nname = "sixth"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        f"[tool.traces.commands]\n{commands}",
        encoding="utf-8",
    )
    (tmp / "sixth.py").write_text(SIXTH, encoding="utf-8")
    inputs = {"pay": {"card": "4111 1111 1111 1111"}}
    for name in SIXTH_NAMES:
        script = f"import sixth\nfrom traces import run\nrun({name!r}, sixth.{name}, {inputs.get(name, {})!r})\n"
        subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env(), capture_output=True, text=True, check=False)
    return tmp


def test_fr_7_reads_and_calls_keep_their_order_and_one_card_or_surname_never_breaks_replay(tmp_path: Path) -> None:
    tmp = sixth_project(tmp_path)
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp / "traces").iterdir())
    assert "4111" not in text and "Wesley" not in text and '"price": 4.99' in text and "per_page=50" in text
    assert mutated(tmp, "") == dict.fromkeys(SIXTH_NAMES, "PASS")
    assert mutated(tmp, "reorder") == {**dict.fromkeys(SIXTH_NAMES, "PASS"), "verify": "FAIL"}
    assert mutated(tmp, "skip") == {**dict.fromkeys(SIXTH_NAMES, "PASS"), "stock": "FAIL"}


def test_fr_7_sixth_judge_shapes_are_redacted_and_plain_values_stay() -> None:
    from traces.redact import Json, Redactor

    def shown(value: object) -> str:
        return json.dumps(Redactor(names=[]).value(cast(Json, value)), ensure_ascii=False)

    free = [
        "Customer SSN: 123456789 on file",
        "social security number 123456789",
        '{"username": "dwhit", "password": "hunter2!x"}',
        "DB_PASSWORD=Sup3rS3cret! APP_ENV=prod",
        "leave it at 1200 ne 45th st apt 3",
    ]
    out = shown(free)
    for word in ("123456789", "hunter2", "Sup3rS3cret", "45th"):
        assert word not in out, out
    assert "on file" in out and "APP_ENV=prod" in out
    record = {
        "default_address": {"address1": "9 Sunset Dr", "city": "Austin"},
        "billing": {"line1": "3 Birch Pl"},
        "street1": "8 Cedar Cir",
        "first_name": "dana",
        "last_name": "whitfield",
        "owner": {"full_name": "dana whitfield"},
        "email": "dw@example.org",
    }
    out = shown(record)
    for word in ("Sunset", "Birch", "Cedar", "dana", "whitfield"):
        assert word not in out, out
    label = Redactor(names=[]).label("refund for Nguy\u1ec5n Th\u1ecb Lan 8")
    assert "Nguy" not in label and "Lan" not in label, label
    kept = {"note": "Your order 4829137765 has shipped", "user": "bot", "next": "?page=2&per_page=50"}
    assert shown(kept) == json.dumps(kept)


SEVENTH = """
import os
from traces import Recorder

MUT = os.environ.get("MUT", "")


def ship(rec: Recorder, memo: str) -> str:
    row = {"line1": "5474 Pine St", "city": "Seattle", "state": "WA", "zip": "98105"}
    a = rec.read("crm", "customer/7", lambda: row)
    rec.call("mail.send", {"body": f"Bill to: {a['line1']}, {a['city']}, {a['state']} {a['zip']}"}, lambda: 1)
    return "sent"


def invoice(rec: Recorder) -> str:
    rec.read("cart", "c/1", lambda: {"total": 12})
    if MUT == "early":
        raise TypeError("new crash before the clock")
    rec.now()
    raise ZeroDivisionError("old crash after the clock")
"""
SEVENTH_NAMES = ("ship", "invoice")


def test_fr_7_a_whole_address_before_its_parts_replays_and_an_earlier_crash_fails(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "seventh"\nversion = "0.1.0"\n\n[tool.traces]\ndir = "traces"\n\n'
        '[tool.traces.commands]\nship = "seventh:ship"\ninvoice = "seventh:invoice"\n',
        encoding="utf-8",
    )
    (tmp_path / "seventh.py").write_text(SEVENTH, encoding="utf-8")
    inputs = {"ship": {"memo": "ship to 5474 Pine St, Seattle, WA 98105"}}
    for name in SEVENTH_NAMES:
        script = f"import seventh\nfrom traces import run\nrun({name!r}, seventh.{name}, {inputs.get(name, {})!r})\n"
        subprocess.run(
            [sys.executable, "-c", script], cwd=tmp_path, env=env(), capture_output=True, text=True, check=False
        )
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "traces").iterdir())
    assert "Pine" not in text and "98105" not in text
    assert mutated(tmp_path, "") == dict.fromkeys(SEVENTH_NAMES, "PASS")
    assert mutated(tmp_path, "early") == {"ship": "PASS", "invoice": "FAIL"}


def test_fr_7_seventh_judge_shapes_are_redacted_and_plain_values_stay() -> None:
    from traces.redact import Json, Redactor

    def shown(value: object, names: list[str] | None = None) -> str:
        return json.dumps(Redactor(names=names or []).value(cast(Json, value)), ensure_ascii=False)

    record = {
        "provider": "Priya Raman",
        "approved_by": "Tom Lee",
        "assigned_to": "Ana Ruiz",
        "bank_account": "000123456789",
        "routing_number": "021000021",
        "note": "See Priya Raman at 9:30.",
    }
    out = shown(record)
    for word in ("Priya", "Raman", "Lee", "Ruiz", "000123456789", "021000021"):
        assert word not in out, out
    free = [
        "pw: Hunter22!",
        "password was set to Tr0ub4dor&3",
        "password Bluebird77",
        "sent to account 000123456789 today",
        "Driver's license WDL12345678",
        "DL# D1234567",
        "call me at 555-0143",
        "Lockbox combo 3916",
        "221B Baker Street, London NW1 6XE",
    ]
    out = shown(free)
    for word in ("Hunter22", "Tr0ub4dor", "Bluebird77", "000123456789", "WDL1", "D1234567", "0143", "3916", "6XE"):
        assert word not in out, out
    assert "London" in out
    kept = ["password reset link sent", "SMS SM2843878627 sent", "zip 98105 is fine. Verification code is"]
    assert shown(kept) == json.dumps(kept)
    titled = shown({"doctor": "Dr. Priya Raman", "note": "Dr. Lee will call"})
    assert "Dr. Lee" in titled and "Priya" not in titled, titled
    cjk = shown({"customer": "李伟", "note": "李伟先生"})
    assert "李伟" not in cjk, cjk


PAY = """
import os


def pay(rec, employee_id, note):
    emp = rec.read("hris", f"employees/{employee_id}", lambda: {"bank": None})
    if os.environ.get("MUT") == "read":
        rec.read("hris", f"benefits/{employee_id}", lambda: {})
    if os.environ.get("MUT") == "call":
        rec.call("audit.log", {"employee": employee_id}, lambda: {"ok": True})
    rec.call("email.send", {"to": "desk@hotel.example", "body": "Guest note: " + note}, lambda: {"status": 202})
    when = rec.now()
    if not emp["bank"]:
        raise ValueError(f"{employee_id} has no bank on file")
    return {"paid": when.isoformat()}
"""

PAY_RECORD = """
from traces import run
from pay import pay
note = "Your verification code is 482913. Bill the room to card 6011-5079-7796-3071 exp 08/27."
run("pay", pay, {"employee_id": "E-1001", "note": note}, frs=["FR-1"])
"""


def test_fr_7_an_extra_step_before_the_same_failure_fails_and_a_code_before_a_card_replays(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.traces]\ndir = "traces"\n\n[tool.traces.commands]\npay = "pay:pay"\n', encoding="utf-8"
    )
    (tmp_path / "PRODUCT.md").write_text("### FR-1: pay\n\n- **Version:** 1\n", encoding="utf-8")
    (tmp_path / "pay.py").write_text(PAY, encoding="utf-8")
    subprocess.run([sys.executable, "-c", PAY_RECORD], cwd=tmp_path, env=env(), check=True, capture_output=True)
    text = next((tmp_path / "traces").glob("*.json")).read_text(encoding="utf-8")
    assert "7796" not in text and "3071" not in text and "<card-1>" in text and "<card-2>-" not in text
    assert statuses(traces(tmp_path, "replay", "--all", "--json")) == ["PASS"]
    for mutation in ("read", "call"):
        done = subprocess.run(
            [sys.executable, str(TRACES), "replay", "--all", "--json"],
            cwd=tmp_path,
            env={**env(), "MUT": mutation},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 1 and statuses(done) == ["FAIL"], done.stdout
    missing = traces(tmp_path, "replay", str(tmp_path / "no-such-folder"))
    assert missing.returncode == 2


def test_fr_7_eighth_judge_shapes_are_redacted_and_plain_values_stay() -> None:
    from traces.redact import Json, Redactor

    def shown(value: object) -> str:
        return json.dumps(Redactor(names=[]).value(cast(Json, value)), ensure_ascii=False)

    record = {
        "supervisor": "Ngozi Okafor",
        "reports_to": "Bjorn Halvorsen",
        "approver": "Giulia Rossi",
        "candidate": "Ayse Demir",
        "worker": {"forename": "Liam", "surname": "Byrne"},
        "pax": [{"first": "Chloe", "last": "Dubois"}],
        "booker": "Rahul Mehta",
        "pnr_name": "MEHTA/RAHUL MR",
        "passengers": [{"born_on": "1987-04-12", "identity_documents": [{"unique_identifier": "TK1234567"}]}],
        "travelers": [{"documents": [{"documentType": "PASSPORT", "number": "TR8834512"}]}],
        "loyalty": {"airline": "AS 88412077", "hotel": "490678681"},
        "known_traveler_number": "TT4481517",
        "direct_deposit": {"acct": "000987654321"},
        "gds_credentials": {"user": "skylark", "pass": "Gd5Pass!"},
        "aadhaar": "2345 6789 0123",
        "cpf": "123.456.789-09",
    }
    out = shown(record)
    planted = ["Ngozi", "Okafor", "Halvorsen", "Rossi", "Demir", "Liam", "Chloe", "Dubois", "Rahul", "MEHTA"]
    planted += ["1987-04-12", "TK1234567", "TR8834512", "88412077", "490678681", "TT4481517", "000987654321"]
    planted += ["Gd5Pass", "2345 6789", "123.456.789"]
    for word in planted:
        assert word not in out, (word, out)
    free = [
        "SSR DOCS NH HK1 P/JPN/TR8834512/JPN/11MAR82/M/01JAN30/WATANABE/KENJI",
        "amadeus client_secret=" + "Vq9ZrT4m" + "Wx8KpL2n",
        "Deliver to 77 Kingsway, Hove BN3 2WN",
        "Flat 302, Sai Residency, 14th Cross, Indiranagar, Bengaluru 560038",
        "Diners 36227206271667 exp 09/28",
        "call 98765 43210",
        "Known traveler number TT4481517",
    ]
    out = shown(free)
    for word in ("TR8834512", "11MAR82", "WATANABE", "Vq9ZrT4m", "Kingsway", "BN3 2WN", "560038", "3622720"):
        assert word not in out, (word, out)
    for word in ("98765", "TT4481517"):
        assert word not in out, (word, out)
    kept = [
        "Your Alaska confirmation code is KXM42P. Your record locator: ABC123.",
        "Hotel in Singapore 238824. Office in Tinley Park 60477.",
    ]
    assert shown(kept) == json.dumps(kept)
    assert shown({"employee": "E-49850", "customer": "CUST-4471"}) == json.dumps(
        {"employee": "E-49850", "customer": "CUST-4471"}
    )


def test_fr_7_replay_samples_two_traces_by_default_and_all_replays_every_one(tmp_path: Path) -> None:
    tmp = project(tmp_path)
    for qty in range(1, 6):
        record(tmp, qty=qty)
    default = json.loads(traces(tmp, "replay", "--json").stdout)
    assert (len(default["results"]), default["corpus"], default["sampled"]) == (2, 5, True)
    assert statuses(traces(tmp, "replay", "--sample", "1", "--json")) == ["PASS"]
    every = json.loads(traces(tmp, "replay", "--all", "--json").stdout)
    assert (len(every["results"]), every["corpus"], every["sampled"]) == (5, 5, False)
