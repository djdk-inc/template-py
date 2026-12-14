# goal_check — the frozen completion checker for a /goal

This is directive 01's "frozen Python completion checker" as code. One TOML
spec defines done for one piece of work. `goal_check.py` runs it and prints
one verdict line that a `/goal` judge can read and can't misread.

Why this shape: the `/goal` judge is a small model. It does not run
commands or read files. It sees only the transcript. So done must show up
in the transcript as an exact line. That line is tied to a digest of the
spec, so loosening a test mid-run is visible.

## Check kinds (mix freely)

| kind    | passes when                                              | use for                         |
|---------|----------------------------------------------------------|---------------------------------|
| `test`  | the command exits 0                                      | pytest, Playwright, budget tests |
| `eval`  | the JSON score on the last stdout line is within `min`/`max` | AI evals, scored runs, latency  |
| `judge` | every sample of an LLM grading full evidence says `VERDICT: PASS` | rubric outcomes code can't check |

[goal.example.toml](goal.example.toml) shows every key.

## Flow

1. **Write the spec** (the frontend agent, per directive 22). Write it
   before the work starts. Name the PRODUCT.md outcomes it covers, and list
   the test and eval files under `frozen`.
2. **Freeze. Red first.**
   `python3 goal_check.py freeze goal.toml`
   Freezing runs every check. A check that is already green proves
   nothing, so freeze refuses it unless it is marked `guard = true`
   (existing behaviour that must stay green). On success it prints the
   digest and a ready-made `/goal` line:

   ```
   /goal `python3 goal_check.py check goal.toml --expect 3f9c…` has been run after
   the last code change in this session, and its output ends with the exact line
   `GOAL CHECK: PASS 5/5 digest=3f9c…`. …
   ```
3. **Fire the session** with that `/goal`. The session iterates. It can
   run `check --only ID` for one check, but that prints `PARTIAL` and never
   `PASS`. Then it runs the full `check`.
4. **Land** (frontend agent). Re-run `check --expect DIGEST` from your own
   copy of the checker and spec on the merged result. The session's
   transcript is evidence, not proof (directive 01).

## The verdict line

The last stdout line is always one of these:

```
GOAL CHECK: PASS 5/5 digest=…              exit 0  — the only "done"
GOAL CHECK: FAIL 3/5 digest=… failed=a,b   exit 1
GOAL CHECK: FAIL digest-mismatch …         exit 1  — spec, checker or a frozen file changed
GOAL CHECK: PARTIAL 1/1 of 5 digest=…      exit 0/1 — --only run, never done
GOAL CHECK: FROZEN 5 checks digest=…       exit 0  — freeze succeeded
GOAL CHECK: SPEC-ERROR …                   exit 2
```

The digest is a hash of the checker, the spec, and every `frozen` file.

## Fails closed (directive 19)

Each of these is a FAIL or a SPEC-ERROR, never a pass:

- an unknown key (a typo such as `mni = 0.8`) or an unknown kind
- no checks at all
- an outcome no check covers, or a check that covers an unlisted outcome
- a `frozen` pattern that matches nothing
- a missing or non-numeric score, or a last line that isn't JSON
- a judge answer with no `VERDICT:` line, or any sample that says FAIL
- a missing evidence file
- a command that isn't found or that times out

## Limits

- Judge evidence is text only. A non-UTF-8 file, such as an image, is a
  FAIL. Grading screenshots is an open gap.
- A session that rewrites the checker itself can print anything. Step 4
  covers this: the frontend re-runs its own copy before landing.
- Checks run in order, one at a time.

## Development

The checker uses the standard library only and needs Python 3.11+.

```bash
python3 -m pytest
```

The tests drive the CLI end to end on synthetic fixtures. The LLM judge is
faked at the edge, so the suite is hermetic and makes no model calls.
