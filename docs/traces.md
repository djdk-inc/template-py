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
- `run` writes `<dir>/<started>-<name>-<id>.json` and returns the outcome and that path. `outcome.value` is the command's real return value for the caller; `status` (ok, fail or crash), `result`, `stdout` and `error` are the redacted copies the trace holds. What the command prints still reaches the terminal. `run` never raises for the command's own errors: a `RuntimeError`, `ValueError`, `LookupError` or `OSError` is `fail` (an expected failure), any other exception is `crash`. A `sys.exit`, a `typer.Exit` or click `Abort` with an exit code, or Ctrl-C is recorded too, then raised again after the trace is written (a non-zero exit is `fail`). A result nested more than 200 levels deep is cut at that depth.
- A read whose fetch raises and a call that raises are recorded with the error, and replay raises the same exception type again (falling back to a `RuntimeError` carrying the type name when the type cannot be rebuilt), so code that catches it replays the same way. An exception whose constructor takes other arguments (`HttpErr(status, url)`) is rebuilt without calling it, and its public attributes (`status`) are kept in the trace as `error_attrs` and set again. In an adapter, write a read or call error as `error` (the message text), `error_type` (the class name), `error_class` (`module:QualName`) and `error_status` (`fail` or `crash`).
- `frs=` may name only FRs that are in PRODUCT.md; an unknown one stops the run before it starts.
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

An FR's version is the `Version: N` line (bold or not, `**Version**: 2`, `- Version: v2`) anywhere inside its `## FR-n` (or `###`, `####`) section in PRODUCT.md, sub-headings included, 1 when the line is missing. Raise it when the FR's behaviour changes on purpose: its traces then replay as RE-RECORD, not FAIL.

## Personal details

Redacted when the trace is written, never later. Each value becomes a placeholder numbered within the trace (`<name-1>`, `<email-1>`, `<phone-1>`, `<address-1>`, `<code-1>`, `<card-1>`, `<secret-1>`, `<id-1>` for ID numbers and birth dates), so the same value keeps the same placeholder everywhere in that trace.

- By pattern anywhere, free text included: emails (`%40` too), phone numbers (US, `+` and `00` international, national formats like `03-6874-9364`, `030 40967794`, `06 24 27 60 56`, `(02) 6157 0683`, `(11) 91234-5678`, `8 (495) 123-45-67`, UK `0`-trunk and `07` mobiles, `206/555-0144`, after `:` or `/`), street addresses (abbreviated or lowercase, number-only streets with a city, PO boxes, `3168-49 …` house ranges, `Unit 5/12 …`, European forms like `Lindellstraße 23, 10372 Berlin`, `12 Rue de Rivoli`, `Calle Mayor 5`, `ul. Marszałkowska 84, 00-514 Warszawa`, Japanese `7-9-7 Shimo-Ochiai, Shinjuku-ku`, and the city, state and postcode left after an address: `London NW1 6XE`, `São Paulo - SP, 01743-755`, `Fitzroy VIC 3065`), codes in common phrasings (`code is 482-913`, `48 29 13`, `482913 is your … code`, `Enter 482913 to verify`, `Use 7731 as your PIN`, the code on the next line or inside HTML tags, after another placeholder (`code to <email-1>. Code: 482913`), `48-29-13`, `K7Q-2MX`, `2FA`/`MFA` and German, French, Spanish, Italian, Polish, Russian, Korean, Japanese and Chinese code words), passwords after `password:` or `password is` and in URLs (`postgres://user:pass@host`), US social security numbers (spaced too), card numbers (Luhn, Amex grouping too) with their `exp 12/27` and `cvv 123`, IBANs, UK NI numbers, and ID numbers after a keyword (`passport no.`, `SIN`, `routing number`, `account number`, `driver's licence`), birth dates after `DOB` or `born`, provider tokens (`ghp_`, `glpat-`, `sk_live_`, `xoxb-`, `shpat_`, Slack webhook URLs, `AKIA`, JWT and the like), bearer tokens and long mixed-case letter-digit tokens (payment object ids like `ch_…`, `cus_…`, `evt_…` are kept). Text is NFC-normalized first, and URL query values are decoded, redacted and encoded again (`?q=Dana+Whitfield`); a value with no `%` escapes and no `+` is left as written, and a `+` in an email (`kai+shop@…`) stays a `+`. A whole number of 15 or 16 digits that passes the Luhn check is a card. A promo code, error code or status code is not a code.
- By key (camelCase and header-style keys count: `accessToken`, `X-Api-Key`): values under keys like `email`, `phone`, `address`, `zip`, `code`, `otp`, `pin`, `cvv`, `password`, `pwd`, `token`, `api_key`, `signing_key`, `secret`, `ssn`, `dob`, `passport_number`, `drivers_license`, `first_name`, `last_name`, `full_name`, and people like `customer`, `recipient`, `sender`, `contact`, `guest`, `passenger`, `doctor`, `tenant`, `ship_to`, `driver`, `children`, `people`, `guardian`, `physician`, `visitor`, `applicant`, `receiver`, `holder`, `names`, `real_name`, `display_name`, `username`, alone, plural or with `_name` (`customer_name`, `recipients`). Any other `…_name` key (`billing_name`, `holderName`) counts when its value looks like a person's name (2 to 4 capitalized words), except keys for things (`product_name`, `brand_name`, `city_name`, `file_name` and the like). `postal_code` and `zip_code` are addresses, and so is a house number (`num`, `house_number`) next to a `street` key. A record under a people key (`customer: {name: …}`, `passengers: [{first: …, last: …}]`) is a person.
- The value has to look like what the key says. A name needs a capital letter, in any script (`Łukasz`, `Иван`, `Đorđe`; a single-letter part like `Ó` counts) (`user: bot` and `customer: cust-4471` are kept: those are logins and ids, not names), a secret is a string of 4 or more characters (`input_tokens: 1532`, `auth: ok` are kept), a code needs 3 or more digits. Keys that only look like it are kept: `status_code`, `currency_code`, `country_code`, `promo_code`, `max_tokens`, `session_count`, `cell`, `parent`, `package_manager`. A record whose name reads as a business (`Trader Joe's`, `… Market`, `… Inc`) is not a person. A bare `name` is kept (products), except in a record that also has an email, phone or address key: that is a person. `to`, `cc`, `bcc` and `from` are people in a record that also has a `subject`, `body` or `message`.
- Once a value is redacted by key, it is redacted everywhere else in the trace too (an email in any case: `AVERY@EXAMPLE.ORG` after `Avery@example.org`), and so is each word of a person's name, hyphenated parts included. Each word gets its own placeholder (`Dana Whitfield` is `<name-1> <name-2>`), so two people who share a surname still differ, and a value built from parts (`4821 Maple Ave, Seattle 98105`) keeps the parts' placeholders, so changing one part is FAIL. A name in a `Name <email>` header is learned too ("Hi Kwame" after `name: Kwame Mensah`, "Kate" after `Mary-Kate O'Neil`). A learned name is caught next to any punctuation (`Kwame:`, `re:Kwame`, `Kwame_M`, `Kwame-Mensah`), but not inside a longer word. Words of three letters or fewer match only as written (`Li`, not `li`); longer name words also match in lowercase (`kwame mensah`), and an initial before a learned name is redacted (`D. Whitfield`).
- Not caught: a name that appears only in free text, with no record or names list to learn it from; hex strings and UUIDs (kept so commit ids and checksums survive; put them under a secret key); a host's name under `host_name` (it is usually a hostname); a building-name address with no house number (`One Microsoft Way`); a lowercase name in a mined run name that no record or names list holds. A learned name word also redacts the same word elsewhere, products included (`Olive` in `Olive Oil` after a customer named Olive).
- Names that show up only in free text: list them in `TRACES_REDACT_NAMES` (comma separated) or in `~/.config/traces/names.txt` (one per line; `TRACES_NAMES_FILE` moves it). List full names (`Marisol Fujimori`): each word then maps to the same placeholder.
- One value in different formats is one placeholder: a phone keeps its last nine digits, an email or name its letters in any case.
- Before the trace is written, the whole trace is redacted once more with everything learned, so a name read before the record that names it is caught too.
- `redacted` in the trace counts the placeholders by kind.
- `digests` in the trace holds a keyed hash (HMAC-SHA256, first 24 hex digits) of each placeholder's value, and `key_id` names the key without revealing it. The key is `TRACES_KEY`, or the file `~/.config/traces/key` (`TRACES_KEY_FILE` moves it), made with mode 600 the first time a trace is recorded or mined. It never goes in a trace. Keep it secret, and copy it to any machine that replays: without the same key, replay falls back to stricter matching (see Replay).

## Replay

`uv run --frozen python src/python/traces replay [dir] [--json]` re-runs each trace's command with its recorded inputs, serving reads, calls and the clock from the trace. No call runs for real. The command sees the redacted values (`<name-1>`), so it should only pass them along, not parse them. Run it from the project root (where `pyproject.toml` is): replay puts that folder on the import path so `[tool.traces.commands]` modules import. Each trace gets one status:

- PASS: the build asked for the same reads and calls, in order, and ended the same way.
- FAIL: it asked for something else (the line names the first difference, like `call 1:`), or ended differently. The only status that exits 1. A value the build itself writes (a support address in the code) gets its own placeholder number in replay. With the trace's key, replay matches it to the trace's placeholder only if the keyed hashes of the two values agree, so a changed constant (`help@` became `sales@`) is FAIL and a constant that is also in the data (a learned word like `Brown` in `Brown Rice`) still passes. Without the key, it matches only to a placeholder the build wrote itself, never to one it was handed in its inputs, reads or call results; then a changed constant in a placeholder's spot is not caught, and a constant that also arrives in the data is FAIL on an unchanged build. Either way, mail sent to a constant address where the trace mailed the customer is FAIL.
- Commands should pass personal values along, not parse or reshape them: a build that slices `<name-1>` or rebuilds it from parts builds a different value than the trace holds and is FAIL. A build that only changes its case (`<NAME-1>`, `.lower()`) is not caught: replay passes it.
- A command whose module cannot import (a missing dependency, a syntax error, an error or `sys.exit` at import) is FAIL with the import error: the build is broken. Replay never imports a module because a trace names it: a recorded error's class is rebuilt only from modules the build already loaded.
- RE-RECORD: an FR the trace names has a newer version than when it was recorded. The trace is not replayed, so it counts under every FR it names; record it again.
- CHANGED: a recorded failure (a negative trace) now ends ok, gets further than the trace (a read, call or clock read past its end), or fails with another error, usually because the build fixed it. On a negative trace, a different read or call where the trace recorded one, a crash where the trace did not crash, or a failure with fewer reads or calls than the trace (it fails earlier) is still FAIL. A hand-edited error in a negative trace's tape replays as CHANGED, since replay cannot tell it from a build change.
- NOT-REPLAYABLE: unknown format, a file that is not JSON (`NaN` included), a malformed body (missing `inputs`, `reads`, `calls`, `clock` or `outcome`; a read without `source`, `key` and exactly one of `value` or `error`; a call without `tool`, object `args` and exactly one of `result` or `error`; an error that is not text; a clock entry without a time; `frs` that is not a map of `FR-n` to whole numbers; a failed run with no `error`; a missing `result` or `stdout`; `started`, `run`, `build`, `stdout`, `key_id`, a read's `source` or `key`, a call's `tool` or an error's type, class or status that is not text; `error_attrs`, `redacted` or `digests` that is not a map; nesting deeper than 210 levels), command not in `[tool.traces.commands]`, or a mined run that kept nothing to replay; the reason is listed.

## Mining past runs

`uv run --frozen python src/python/traces mine SOURCE --adapter module:function --out DIR` reads SOURCE (never writes it) and writes one traces/1 case per past run, as `DIR/<n>-<redacted name>.json`, so two runs never share a file. Mining again into the same DIR removes the cases it mined before, so each run appears once; if two runs share a name, it stops before removing or writing anything. The adapter takes the SOURCE path and yields `traces.Mined` or a dict with the same fields:

- `name`, `command`, `polarity` (`positive` or `negative`), `why` (why that is the run's polarity), `frs` (`{"FR-1": 1}`), `started`.
- `trace`: the run's `inputs`, `reads`, `calls`, `clock`, `outcome`, `result`, `stdout`, `error` when the old run kept them; leave it out and give `why_not` when it didn't. Everything is redacted on the way in.

`traces report DIR` counts how many runs are replayable and lists the reasons the rest are not, with files that are not JSON or not well-formed counted as not replayable.
