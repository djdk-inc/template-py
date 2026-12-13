# Traces

Every run of a command leaves one replayable trace; `traces replay` re-runs the traces against the current build as eval cases. PRODUCT.md FR-6 holds the outcome, HISTORY.md the reasons.

## Recording

```python
from traces import Recorder, run


def order(rec: Recorder, customer: str, item: str, qty: int) -> dict[str, object]:
    stock = rec.read("store", f"stock/{item}", lambda: fetch_stock(item))
    when = rec.now()
    receipt = rec.call("cart.add", {"item": item, "qty": qty}, lambda: add_to_cart(item, qty))
    return {"receipt": receipt, "at": when.isoformat()}


outcome, path = run("order", order, {"customer": "c7", "item": "tofu", "qty": 2}, frs=["FR-1", "FR-2"])
```

- The command takes the recorder first, then the inputs as keyword arguments. Every outside read goes through `rec.read(source, key, fetch)`, every action through `rec.call(tool, args, do)`, every clock read through `rec.now()`. Inputs, reads, call results and the return value must be JSON-able.
- `run` writes `<dir>/<started>-<name>-<id>.json` and returns the outcome (`status` ok, fail or crash; `result`; `stdout`; `error`) and that path. It never raises for the command's own errors: a `RuntimeError`, `ValueError`, `LookupError` or `OSError` is `fail` (an expected failure), any other exception is `crash`.
- `root=` names the project folder (default: the nearest folder upward with a `pyproject.toml`), which decides the settings and traces folder.
- `build` is the project's git commit (`unknown` outside git); `frs` maps each FR named in `frs=` to its current version.

## Settings (`pyproject.toml`)

```toml
[tool.traces]
dir = "work/traces"      # where traces land and replay looks; TRACES_DIR overrides
product = "PRODUCT.md"   # where FR versions are read

[tool.traces.commands]
order = "shop:order"     # trace command name = module:function replay calls
```

## FR versions

An FR's version is the `- **Version:** N` line inside its `## FR-n` (or `###`) block in PRODUCT.md, 1 when the line is missing. Raise it when the FR's behaviour changes on purpose: its traces then replay as RE-RECORD, not FAIL.

## Personal details

Redacted when the trace is written, never later. Each value becomes a placeholder numbered within the trace (`<name-1>`, `<email-1>`, `<phone-1>`, `<address-1>`, `<code-1>`, `<card-1>`, `<secret-1>`), so the same value keeps the same placeholder everywhere in that trace.

- By pattern anywhere, free text included: emails, phone numbers, street addresses, codes next to a word like code, OTP or PIN, card numbers (Luhn), bearer tokens and long mixed letter-digit tokens.
- By key: values under keys like `email`, `phone`, `address`, `zip`, `code`, `otp`, `pin`, `password`, `token`, `secret`, `first_name`, `last_name`, `full_name`, `customer`, `recipient`, `sender`, `contact`, `guest`, `username`. A bare `name` is kept (products), except in a record that also has an email, phone or address key: that is a person.
- Once a value is redacted by key, it is redacted everywhere else in the trace too, and so is each word of a person's name ("Hi Kwame" after `name: Kwame Mensah`).
- Names that show up only in free text: list them in `TRACES_REDACT_NAMES` (comma separated) or in `~/.config/traces/names.txt` (one per line; `TRACES_NAMES_FILE` moves it). List full names (`Marisol Fujimori`): each word then maps to the same placeholder.
- Before the trace is written, the whole trace is redacted once more with everything learned, so a name read before the record that names it is caught too.
- `redacted` in the trace counts the placeholders by kind.

## Replay

`uv run --frozen python src/python/traces replay [dir] [--json]` re-runs each trace's command with its recorded inputs, serving reads, calls and the clock from the trace. No call runs for real. The command sees the redacted values (`<name-1>`), so it should only pass them along, not parse them. Run it from the project root (where `pyproject.toml` is): replay puts that folder on the import path so `[tool.traces.commands]` modules import. Each trace gets one status:

- PASS: the build asked for the same reads and calls, in order, and ended the same way.
- FAIL: it asked for something else (the line names the first difference, like `call 1:`), or ended differently. The only status that exits 1.
- RE-RECORD: an FR the trace names has a newer version than when it was recorded. The trace is not replayed, so it counts under every FR it names; record it again.
- CHANGED: a recorded failure (a negative trace) now ends differently, usually because the build fixed it. A build that crashes where the trace did not is FAIL.
- NOT-REPLAYABLE: unknown format, command not in `[tool.traces.commands]`, or a mined run that kept nothing to replay; the reason is listed.

## Mining past runs

`uv run --frozen python src/python/traces mine SOURCE --adapter module:function --out DIR` reads SOURCE (never writes it) and writes one traces/1 case per past run. The adapter takes the SOURCE path and yields `traces.Mined` or a dict with the same fields:

- `name`, `command`, `polarity` (`positive` or `negative`), `why` (why that is the run's polarity), `frs` (`{"FR-1": 1}`), `started`.
- `trace`: the run's `inputs`, `reads`, `calls`, `clock`, `outcome`, `result`, `stdout`, `error` when the old run kept them; leave it out and give `why_not` when it didn't. Everything is redacted on the way in.

`traces report DIR` counts how many runs are replayable and lists the reasons the rest are not.
