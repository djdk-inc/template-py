# <Project name>: product features

Every user-visible behavior of <project name>. Update this file in the same change that changes a behavior.

<!--
HOW TO USE THIS FILE
- Replace every <placeholder> with the project's real content, then delete this comment.
- One workflow per user journey under User workflows, then one numbered section per feature area, in the shape of section 1 below.
- State defaults, limits, and edge cases as rules a reader can test.
- A feature is not done until its section here matches what shipped.
-->

## User workflows

Each workflow is one user journey, from the trigger that starts it to the result it ends on, and every feature request belongs to one. Its diagram shows the user's steps as nodes, each tagged with the FR whose outcome it delivers, and the data each step hands on as edge labels, with stores as cylinders. A user or a developer should see from the diagram alone how the journey starts, how it ends, and how the series of outcomes gets there.

### W1: <Workflow name>

Starts when <trigger>. Ends when <the result the user has>. The shape, for a tiny import-and-report app:

```mermaid
flowchart LR
    T([User drops a CSV]) -->|rows: date, amount| A[Import rows · FR-1]
    A -->|ledger rows| DB[(ledger.db)]
    DB -->|totals by month| B[Build report · FR-2]
    B -->|report.html| E([User reads the monthly report])
```

### W2: A run leaves a trace, and traces replay as evals

Starts when a command runs. Ends when `traces replay` says whether the current build still does what every past run did.

```mermaid
flowchart LR
    C([Developer runs a command]) -->|reads · calls · clock| R[Record through traces.run · FR-7]
    R -->|redacted traces/1| T[(traces dir)]
    T -->|each trace| P[Replay in shadow · FR-7]
    P -->|pass · fail · re-record · changed| E([Developer reads the replay report])
```

## 1. <First feature>

**<Feature name>** (<how the user triggers it>) does <what it does>, in this order: <step 1>, <step 2>, <step 3>.

- Default: <default value>. Range / limits: <limits>.
- Edge case: <what happens at the boundary>.
- The user then sees *"<exact success message>"* or *"<exact failure message>"*.

## 2. Settings

- Every on/off setting has one named default. Only settings the user changed are stored; the rest follow the default, so a later release can change a default for them.
- Changes save at once, and the user sees *"Saved."*

## 3. Privacy and permissions

- <What leaves the user's machine: ideally "Nothing leaves your computer.">
- Permissions this project needs, and why:
  - `<permission>`: <reason>

## 4. Known gaps

From `uv run --locked python evals/run.py` (`evals/baseline.json`):

- <Gap the evals currently record, or "None recorded yet.">

## 5. Roadmap

Not built yet.

- **<Roadmap item>**: <what it would do, and what it needs before it can start>.

## Owner inputs

Everything only the owner can give (a login, a key or secret, a device, a file or export, a consent, a decision), found when each request is workshopped, so no request ends at "needs the owner" for something nobody planned for. Each request's **Owner inputs:** line names the numbers it needs. Number each item once, say how the owner gives it (a private file a cloud run needs goes in by a named route, such as a managed secret or a Drive folder the run reads), and mark it `waiting` or `given`:

<!-- 1. **<What the owner gives>** (<where it goes, how>): waiting -->

None yet.

---

## Feature requests

The owner publishes feature requests here and sticks an agent on them. This section is the queue; `HISTORY.md` is where finished work explains itself.

### Format

There is one FR format (development directive 46). A new FR is a folder, `PRODUCT/FR-<n>/` with no leading zero, and every file in it starts `FR_<n>_`:

- `FR_<n>_FEATURE.html`: the FR page. Copy [docs/FR_TEMPLATE.html](docs/FR_TEMPLATE.html); `frlint` reads each element marked `data-field`. Keep the prose light and link each concrete noun to a note in the page's appendix, by its proper name with a direct link ("GCP service account `reader@<project>.iam.gserviceaccount.com`" to its console page, never "a service account").
- `FR_<n>_EVAL.py`: the eval, Python on Inspect AI, one sample per acceptance line, against the real system, read-only first.
- `FR_<n>_CR.md`: the clean room's record, and any other `FR_<n>_<name>.*` artifact.

`PRODUCT/PROJECT.md` holds the project context and numbers the owner inputs; `PRODUCT/README.md` is the index `frlint` writes, IN PROGRESS, then OPEN, then RESOLVED, each FR with its one-liner, status and PR.

- An FR's number is reserved before its workshop: its folder holding only `.reserved` is committed straight to main, so an FR started at the same time takes the next number. A dropped FR's folder is deleted; git history is its record.
- Every new feature is workshopped with the owner before it is built: the outcome line (one crisp outcome, the North Star that anything off it is split from), whether the eval decides it, the user workflow, the system and data flow as an annotated drawing, how it works in plain words, how testing works, dependencies, a quick technical sketch, security risks and edge cases, and scope kept to the least that delivers the outcome. After scope, every noun and verb is grounded in a real thing. The workshop is a review loop until the owner and Claude both sign off, first on the FR and then on its eval.
- Status is OPEN (filed or in workshop), IN PROGRESS (signed off and being built, on its own branch in its own session) or RESOLVED (its PR merged, with the PR linked). IN PROGRESS and RESOLVED need `FR_<n>_EVAL.py`.
- Scope lists only what is in; anything cut is gone. Scope and the design add no approval or review step to the owner's day-to-day flow.
- A "you, once" dependency is numbered under Owner inputs in `PRODUCT/PROJECT.md` and named on the page as `owner input <n>`; an FR never assumes the answer to an owner input still `waiting`: it names the default it builds to.
- `frlint` (development directive 31) fails the gate when a field is missing, a placeholder is left, an IN PROGRESS or RESOLVED FR has no eval, an owner input is unlisted, or the index is stale. The FRs already in this file keep the list form (`- **Name:** value`) and its contract (`open` or `done`); they are not migrated.

### Agent pickup instructions

An agent picking up a feature request:

1. Read this file, `AGENTS.md`, and `HISTORY.md` first.
2. Take the lowest-numbered FR whose workshop the owner signed off, unless the owner names one, and set it IN PROGRESS. An OPEN FR is not built: it is workshopped with the owner, in the format above, until he signs off (development directive 46).
3. Check its Owner inputs first: an item still `waiting` blocks only the steps that need it, so build and prove everything else, then name the item in one line.
4. Note what exists so far on the FR page when an FR is only partly built.
5. Build it end to end: the recorded-fixture eval first, then the code, then the live eval against the real system, read-only first; tests or evals that fail before and pass after and name the FR (`tests/conformance/test_fr_coverage.py` fails a `done` FR no test or eval names), and the numbered section and the FR's workflow diagram above updated to describe the shipped behavior.
6. Prove it in a clean room (development directive 39): a fresh checkout, a blind executor on randomized input, a separate judge reading the real system; one judge may cover several FRs. After three rounds that still find an unmet outcome or an eval gap, stop: note `clean room: 3 rounds, <what is still unmet>` on the FR page and report it as one line. Report every FR as one line: `FRn: <one-liner>, <status>`.
7. On completion, set the status to RESOLVED with its PR linked (development directives 31, 46), and add the reasoning to `HISTORY.md` — the code carries no comments, so the reasons live there.
8. Push the branch. There is no CI: the pre-push hook is the gate, and it is never skipped. A pushed, green branch is ready to land, and `main` moves only through the shared `land <branch...>`.
9. An FR you cannot finish stays IN PROGRESS with one line on its page saying what blocks it. Never silently drop one; removing a request needs the owner's word and a reason in `HISTORY.md`.

### W3: A session starts on the template and its work lands

Starts when a session opens in a project made from this template. Ends when its change is on the trunk through the gate and `land`.

```mermaid
flowchart LR
    S([Session opens]) -->|repos · tools · secrets| A[Prove access · FR-5]
    A -->|preflight lines| G[Start green · FR-6]
    G -->|edits| R[Rules run as tools · FR-2]
    R -->|commit · push| H[Hooks through lefthook · FR-4]
    H -->|green gate| L[Merge and land · FR-3]
    L --> D([Change on the trunk])
```

### Queue

New FRs go in [PRODUCT/](PRODUCT/README.md), in the format above. The FRs below were written before it and keep the list form.

### FR-5: Sessions prove their access before they work

- **Outcome:** a session started in a project made from this template learns when it runs `preflight`, with no model tokens, whether it can read and push its repos, has its tools and deps, and can reach its secrets, one line per problem (development directive 35).
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W3: a session starts on the template and its work lands
- **Why:** on 2026-12-13 about ten one-time cloud runs failed before any work on GitHub 403s, an invalid token and gcloud with no account, each found only after the session had started.
- **Acceptance:**
  - `preflight` run from template-py's `devtools/` reads `preflight.toml`; no hook runs it.
- **Status:** done
- **PR:** https://github.com/djdk-inc/template-py/pull/11
- **Eval:** `tests/e2e/test_fr_5_preflight.py`; the checks themselves: `devtools/preflight/tests/test_cases.py`
- **Live eval:** none yet
- **Source:** David, voice call, 2026-12-13

### FR-6: Every new repo starts green

- **Outcome:** a project made from this template passes preflight in its first cloud session with no edits, and a red preflight reports its cause without blocking any tool call (development FR-10, FR-11; directive 35).
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W3: a session starts on the template and its work lands
- **Why:** on 2026-12-13, 11 of 13 repos needed a rollout PR to get preflight, and sessions read past red lines and failed late on shallow clones and git 2.43.
- **Acceptance:**
  - `preflight.toml` sets floors for uv, git (git 2.43, the cloud image; setup.sh upgrades it when land needs more) and gh.
  - A red preflight prints its red lines and blocks nothing: no hook denies an edit, command, commit, push or landing.
- **Status:** done
- **PR:** https://github.com/djdk-inc/template-py/pull/15, https://github.com/djdk-inc/template-py/pull/17
- **Eval:** `tests/e2e/test_fr_6_starts_green.py`; `devtools/preflight/tests/test_cases.py`
- **Live eval:** none yet
- **Source:** David, 2026-12-13: "structurally fix these and backport them into development / default environment / template-py"

### FR-2: The template's own rules run as tools

- **Outcome:** every rule the toolchain review checked (no comments, directives as checks, hooks for pushing and landing, ruff, ast-grep and uv in the gate) is enforced by a tool a test runs, not by prose.
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W3: a session starts on the template and its work lands
- **Why:** the 2026-12-08 toolchain review found comments left in the tree, directives kept as prose, and gate steps invoked more than one way; the fixes landed piecemeal and nothing proves them together.
- **Acceptance:**
  - A comment in a Python, Bash, YAML or TOML file is rejected by the repo's checkers, and a shebang is not.
  - Every directive through `directives_through` in `enforcement.toml` names checks that exist in the tree, or gives a prose reason.
  - A push runs the gate through the pre-push hook, and a red gate refuses the push.
  - A push straight to main is refused before it leaves the machine.
  - The full gate runs ruff lint and format, ast-grep, pyright, pytest and gitleaks, and every Python tool in it runs through uv, held to uv.lock.
- **Status:** done
- **PR:** https://github.com/djdk-inc/template-py/commit/7254ef345835ea79f8d58da55b4543842e4bd5fc
- **Eval:** `tests/e2e/test_fr_2_toolchain.py`
- **Live eval:** none yet
- **Source:** the toolchain review of 2026-12-08 (questions 1–4 and the TOML, YAML and Bash comment follow-up)

### FR-3: Work is merged and landed

- **Outcome:** A session's work ends on the trunk, through the gate and `land`, with its worktree and branches removed, and one test says whether that is true.
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W3: a session starts on the template and its work lands
- **Why:** Sessions stopped short of landing and waited on the owner; the old Stop gate and guard rules enforced steps, not the outcome (`goals/land.md`).
- **Acceptance:**
  - `goals/test_land.py <branch>` exits 0 only when the branch's change is on the trunk, passed the gate, and no worktree, local branch or pushed branch is left; every other state exits with its own code and names the next action.
  - A push to the trunk from anywhere but `land`'s scratch tree is refused, and with no remote `HEAD` every push is refused before the gate runs.
  - A green push of a clean `HEAD` records the pushed branch, and the land test still finds that record after the branch is deleted.
  - `scripts/release.py` moves the trunk only through `land`: it bumps the version on a `release/vX.Y.Z` branch, lands it, tags the landed commit, and deletes the branch.
  - A session given the `/goal` line in `goals/land.md` takes a trivial change from branch to landed with zero interrupts.
- **Status:** done
- **PR:** https://github.com/djdk-inc/template-py/commit/638e8b01f632d9190a346e4415e8ebc395831547
- **Eval:** `goals/test_land_acceptance.py`
- **Live eval:** none yet
- **Source:** the owner's "goals instead of gates" brief, 2026-12-08

### FR-4: Git hooks run only through lefthook

- **Outcome:** every git hook is a lefthook stub that runs the pinned lefthook, and a hook that cannot run refuses the commit or push instead of passing.
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W3: a session starts on the template and its work lands
- **Why:** on 2026-12-10 the shared `.git/hooks` stubs named a deleted worktree's lefthook; with no lefthook on `PATH` each hook printed `Can't find lefthook in PATH` and exited 0, so the pre-push gate was skipped.
- **Acceptance:**
  - Every hook stub runs the pinned lefthook through uv, held to uv.lock, whichever checkout installed it.
  - With `uv` missing from `PATH`, a hook refuses the commit or push instead of passing.
  - `scripts/setup.py` leaves the hooks directory holding lefthook's stubs and none of git's `.sample` hooks.
- **Status:** done
- **PR:** https://github.com/djdk-inc/template-py/commit/0174ababc679a3f4c04f81e1679b158c8818442b
- **Eval:** `tests/e2e/test_fr_4_hooks.py`
- **Live eval:** none yet
- **Source:** the owner's report "our git hooks are broken, we should be using just lefthook", 2026-12-10

### FR-7: Every run leaves a replayable trace, and traces replay as evals

- **Outcome:** every run of a project made from this template writes one redacted `traces/1` trace (inputs, reads, calls, clock, output, outcome, FR ids and versions), and `traces replay` re-runs the traces against the current build in shadow mode, failing only on a real regression: a trace whose FR changed version on purpose is listed to re-record, and a recorded failure the build no longer repeats is listed as changed (development FR-15 to FR-18, directive 38).
- **Version:** 1
- **Substrate:** cloud
- **Owner inputs:** none
- **Workflow:** W2: record through traces.run, then replay in shadow
- **Acceptance:**
  - A run, failed or not, leaves one trace with its reads, calls, clock and FRs, and no planted name, email, phone number, street address, code, card number or secret.
  - An unchanged build passes every trace without running a side effect; a changed call fails naming the first divergence.
  - Raising an FR's `**Version:**` turns only its traces into re-record; an unknown format or missing command is not replayable; a fixed failure is changed, not failed.
  - Mining past runs lists each once, replayable or with its reason, redacted the same way.
  - A trace recorded at a commit this build does not contain (an unmerged branch) is listed not-replayable, never scored; one at an ancestor commit, or with no recorded commit, is scored.
  - By default replay runs a random sample of 2 traces and says how many the folder holds; `--sample N` picks another count and `--all` replays every trace.
- **Status:** open (partly done: built and gate-green; the eighth blind round found ten gaps, all fixed and tested in e6c88be, not re-judged)
- **PR:** https://github.com/djdk-inc/template-py/commit/66d3a01e30, https://github.com/djdk-inc/template-py/commit/e6c88bede6
- **Eval:** `tests/e2e/test_fr_7_traces.py`; `evals/run.py` case `traces-001`
- **Live eval:** groceries' real past runs mined and replayed read-only through djdk-inc/groceries `src/python/groceries/evals/traces_adapter.py` (Mac runs for the newest ones)
- **Source:** the owner, 2026-12-13: "structurally fix these and backport them into development / default environment / template-py"
