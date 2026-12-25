# History

Why this project's code is the way it is. The code has no comments; the reasons live here.

<!--
HOW TO USE THIS FILE
- One section per area of the code, named for the decision, not the date.
- Each section starts with the files it covers, then the reasons: what was tried,
  what broke, and why the current shape won.
- Add a section in the same change that makes a non-obvious decision.
- Facts only: no release notes, no test reports — those live elsewhere.
-->

## 2026-12-21 — frsetup prefetches into an empty environment (devtools 0.2.8)

The prefetch synced `.venv`, which downloads nothing it already holds, so a wheel the cache had lost since (FR20's
mypy, after a cache cleanup) turned the offline proof red. It now syncs a throwaway environment. The same pass
corrected the run policy's "delete the home folder" example to `rm -rf ~`: the deny rules refuse the home folder
itself, not every path under it.

## Setup tools answer `--version` (2026-12-14)
`devtools/toolversion/`, `devtools/{preflight,land,fanout,lease,macjob}/__init__.py`. preflight probes every tool it needs with `<tool> --version` (`version_tuple`), and the setup script and the coordinator probe the same way, but none of the five setup tools had the flag: argparse refused it with exit 2, and lease and macjob (required subcommand) never reached a parser result at all. Each parser now registers `--version`, which prints `<tool> <devtools version>` and exits 0; the version is the installed distribution's, else this tree's `pyproject.toml`, from one helper so the five cannot drift. `toolversion/tests/test_version.py` runs each tool's real CLI and reads the version from `pyproject.toml`, and fails when a new console script is neither covered nor named as out of scope.

## setup.sh puts the session on its FR branch (2026-12-14)

FR-28 (security-infrastructure). The start card sets `FR_BRANCH` (`work/fr-<n>-<slug>`) in the session's environment and `devtools/setup.sh` reads it, because the session cannot choose its own branch name before it knows which FR it is for. For each checkout with `FR_BRANCH` set, the branch is checked out when it exists on origin and otherwise made from origin's default branch and pushed; only the FR branch is ever pushed, so main cannot move, and a second run checks out the same branch and creates no other. A name that does not match `work/fr-<n>-<slug>` is not used (it would reach a git argument) and is recorded as `fr-branch` in `setup-failures`, which preflight reports red. Published as `setup:0.1.3`.

## uv, git, gh and devtools install from the djdk-inc Artifact Registry (2026-12-14)

FR-38 (security-infrastructure). A fresh cloud session installs uv, git, gh and devtools only from the generic Artifact Registry repo `djdk-inc` (project djdk-inc, us-west1), with no template-py checkout. Generic over a Python repo: the Default environment's network secret already covers `artifactregistry.googleapis.com`, so plain curl downloads each file with no client, no new repo or IAM grant and no second host; a Python repo would need the `us-west1-python.pkg.dev` host added to the secret. The conda-forge git/gh package files, micromamba, the uv tarball, a pure-Python PyYAML 6.0.4 wheel built from its pinned sdist and the devtools wheel are packages `git`, `gh`, `micromamba`, `uv`, `pyyaml` and `devtools`; `devtools/setup.sh` pins every file's sha256 and is itself published as `setup:<version>`. `setup.sh` moved out of the `preflight` module so the devtools wheel does not contain the pin of its own hash. The git/gh files keep the sha256 pins they had from conda-forge. Only the owner's gcloud account publishes. `preflight` no longer lists djdk-inc/template-py as a repo to read and push, and the `[devtools]` commit pin and its drift check are gone: the pin lives in `setup.sh`. The SessionStart hook runs the installed `preflight`; `scripts/hooks/dev_tools.py install` (Mac, opt-in) downloads the pinned wheels with gcloud.

## The gate and hooks install devtools from template-py (2026-12-14)

`scripts/gate.py` (`DEVTOOLS_SOURCE`), `scripts/hooks/dev_tools.py` (`DEVTOOLS`) and the fanout skill install mirror, frlint, frgroup, autonomy and land from `git+https://github.com/djdk-inc/template-py@<commit>#subdirectory=devtools`, a template-py commit holding `devtools/`, instead of djdk-inc/development, which is now prose only. `devtools/preflight.toml` pins the same commit for the cloud setup script. Each pin is bumped in a commit after the one it names lands.

## devtools: development's toolchain lives here (2026-12-14)

The owner's call: development is prose only (AGENTS.md and directives), and every piece of Python tooling lives in template-py. `devtools/` is development's toolchain as it stood at development 77054a75 (land, autonomy, paved, policy, fanout, preflight, mirror, frlint, frgroup, lease, macjob, enforcement, permits, checker, safe_async), with its own pyproject, lock, tests, FRs and gate (`devtools/gate.py`, a Python port of development's `.githooks/check`). It stays a separate project so its install (`git archive` of the pinned commit's `devtools/`, or `uv tool install ...#subdirectory=devtools`) carries none of the template, and so the template's tree, comment, lint and lock-flag rules, written for derived projects, don't apply to it; `scripts/check.py` fails a derived project that copies it. The gate runs `devtools/gate.py` when a push touches it, and mirror and pins cover it from the root (Dependabot has a `/devtools` uv entry). `devtools/preflight/setup.sh` now archives template-py's `devtools/` at the pin in `devtools/preflight.toml`, and links `~/.local/bin/ruff` to template-py's locked ruff, so a bare `ruff` matches the gate's version. development's `.githooks` gate went away with Lefthook as the one gate; its `.githooks/pre-push` survives as a `land` test fixture.

## <Area or decision>

`<path/to/file>`, `<path/to/other-file>`

- <The decision, and the reason for it.>
- <What the alternative was, and what it cost or broke.>

## Replayable traces

`src/python/traces/`, `src/python/main.py`, `evals/fixtures/traces/`

- Development FR-15 to FR-18 and directive 38 (2026-12-13). In groceries, 459 of 466 past runs could not be replayed because each command recorded its own shape or nothing, and FR-015's intended change broke 6 recorded replay targets that then read as regressions.
- One format (`traces/1`) for every command: reads, calls and the clock all go through the recorder, so replay serves them from the trace and no side effect runs. Divergence is a `BaseException` so a command's own `except Exception` cannot hide it.
- Redaction happens at capture, never later: a trace on disk never held the raw value. Placeholders are numbered per trace (`<email-1>`), so equal values stay equal and replay compares redacted with redacted. A salted hash was rejected: phone numbers are few enough to brute-force. Person names come from keys (`first_name`, `recipient`) and a list outside the repo (`~/.config/traces/names.txt` or `TRACES_REDACT_NAMES`); a bare `name` key is kept, since it is usually a product.
- An FR's `**Version:**` line (1 when absent) is what tells an intended change from a regression: replay turns traces of a changed FR into re-record and never runs them.
- A negative trace (a recorded failure) passes when the build fails the same way; when it no longer does it is changed, not failed, because the recording cannot judge a fix (groceries FR-017's rule).
- A long token counts as a secret only when one of its `-`/`_` segments is 20+ characters of mixed letters and digits and not plain lowercase hex: the first pattern redacted groceries run ids (`20261213T052643-checkout-coupons`) and would have redacted git shas.
- An adapter may yield plain dicts, so a project's adapter needs no import of this library (groceries runs on Python 3.14 with its own environment).
- The first clean room (2026-12-13) found two leaks of the same root: names were redacted only from a configured list, so a contact record's `name` stayed in four traces, and a customer id redacted under its `customer` key stayed raw in the read key built from it, so the unchanged build replayed FAIL. A value redacted by key is now redacted everywhere else in the trace, a `name` beside an email, phone or address key is a person, and each word of a person's name maps to the same placeholder as the whole name, so a greeting built from the first name still replays.
- The second clean room found that `8653 Lakeview Avenue.` in a sentence took the period into its match, so it got a second placeholder and the unchanged build replayed FAIL; and a name read before the record that names it stayed raw. Known values are now replaced before the patterns run, an address never takes a trailing period, and the whole trace is redacted once more with everything learned just before it is written. A placeholder is never learned as a value.
- The blind judge (2026-12-13, three seeds) found 17 gaps the tests missed. Leaks: a code before a full stop, codes written first, bare and international phones, lowercase addresses, ZIPs, AWS and Slack tokens, camelCase and header keys, `customer_name`, two-letter and hyphenated name parts. Replay: a constant in the code took another placeholder number, a caught call error came back as another type, failed reads and `sys.exit` left no record, a corrupt body FAILed, a Version line under a sub-heading was missed, and a negative trace hid a changed read. Mining: names that redacted alike overwrote each other and `run` kept the raw name. Replay now numbers its own placeholders from 1001 and binds each to the trace's one in the same place; errors keep their class (`error_class`) and are raised again as that class; the rest are fixed where found and each has a test. `customer: 12` stays: a value with no letters is an id, and redacting digits turned `$12.99` into a placeholder. `run` now hands its caller the real value and lets printing through, since a real CLI cannot show its user placeholders.
- The second blind judge (2026-12-13, five new seeds) found 14 more. The worst: replay bound a fresh placeholder to any unbound one in the trace, so mail to a constant address where the trace mailed the customer, a house card in place of the customer's, and another token all passed. Replay now binds only to placeholders the build wrote itself, never to ones served from inputs, reads or results. Key rules also redacted plain numbers (`input_tokens`, `status_code: 200`) and any 13-digit Luhn-valid number (millisecond timestamps), so unchanged builds failed; each kind now checks the value's shape (names need a capital, secrets are strings, cards are 15 or 16 bare digits or separated groups), and an id with no capital is no longer a name. Learned names are now caught beside `:`, `-`, `_` and `.`, in mined run names too. Literal matching recompiled every learned value on each string, which made 800 people take 83 s; it now indexes values by their first word and compiles only those a string holds (800 people: about 1 s). Replay numbers its placeholders above the trace's largest, so a trace with more than 1000 people no longer collides. Damaged entries and a non-map `frs` are not replayable, mining again replaces its earlier cases, and a negative trace that now reads the clock is changed.
- The third blind judge (2026-12-13, five new seeds) found 17 more. The worst: a whole name was one placeholder, so a build that greeted Kwame Whitfield where the trace greeted Dana Whitfield passed, and a value built from parts (an address, a key line holding a token) became one fresh placeholder, so changing one part passed. Names now get one placeholder per word and composed values keep their parts' placeholders; tokens found by pattern are learned like keyed values, so a token read from a vault and sent in a header matches. A command module that cannot import is now FAIL (it was NOT-REPLAYABLE, exit 0); more damaged bodies (`NaN`, both value and error, missing fields, deep nesting) are not replayable; `typer.Exit` keeps its exit code; exceptions with other constructor arguments replay with their attributes; Version lines in other formats count; more key and pattern shapes (driver's licences, `driver`, `children`, `people`, UK mobiles, Slack webhooks, `shpat_`) are redacted, and mined run names lose slug names and addresses.
- A replayed call error keeps its recorded type name in the outcome, but the command sees it as a `RuntimeError`; code that catches a specific exception type from a call cannot be replayed exactly.

## Isolated parallel execution

`scripts/worktree.py`, `scripts/land.py`

- Development directive 16, written after a day of parallel work in another project ran in one shared tree (2026-12-03): a PRODUCT.md register row was clobbered, a merge-conflict marker was committed, FR numbers collided, agents staged each other's files, and one workstream's uncommitted changes broke another's test runs.
- Each workstream gets its own session, branch (`work/<name>`), and worktree (`../<repo>-worktrees/<name>`). Landing is one sequential step: lock, rebase onto `main`, fast-forward, gate once on the merged result, push only on green. FR numbers are allocated by the landing step from an `FR-NNN` placeholder, so a number exists exactly once.

## Local releases

`scripts/release.py`, `.github/workflows/ci.yml`

- A release path that depends on a single external CI is a single point of failure: on 2026-12-03 a GitHub billing flag froze a full day of finished work in another project at the old build. Releases are therefore cut locally — bump, build, gate, tag, push, `gh release create` — and the workflow is kept only as a manual mirror that re-runs the gate.
- The first real release attempt (v0.1.1, 2026-12-09) found the path had never worked: the bump rewrote `pyproject.toml`'s version but not `uv.lock`, which records the project's own version, so the release's own gate failed at `uv sync --locked` before building anything. `bump` now rewrites the project's version line in both files. It does not call `uv lock`: a relock re-resolves every dependency, which needs the index (`--offline` failed once `pygit2` was not cached) and can move a pinned version inside a release. `tests/unit/test_release.py` bumps a copy and has uv itself check the lock offline.
- The second attempt failed on `test_the_version_lives_only_in_pyproject`: FR-3's release test wrote its throwaway project's versions as literals (`version ... == "0.1.1"`), so the template's own bump to 0.1.1 gave the version a second home. The test now names them `FIXTURE_VERSION` and `RELEASED_VERSION`, so no literal version follows the word in any tracked file but `pyproject.toml`. The same attempt was also refused by two session worktrees left under `.claude/worktrees/` in the main checkout, each with its own `budgets.toml` and `enforcement.toml`; a release runs its full gate from the main checkout, so that folder has to be empty when one is cut.

## Per-run test scratch and hostile fixtures

`tests/conftest.py`, `tests/rendering/hostile_media.py`, `tests/rendering/test_hostile_media.py`

- The same 2026-12-03 run filled the shared 512 MB `/tmp` until test failures were disk failures, not code failures. Every pytest run now gets its own `work/test-tmp/<run>` as `TMPDIR`, removed at session end.
- The hostile fixtures exist because the day's visible defects passed every structural test: the tests asserted boxes, never that media paints or fails the way real media fails. They live in an optional module (`tests/rendering/`, marker `rendering`) because not every Python project renders a surface; projects that do keep them, projects that don't delete the folder and the marker.

## Zero-prompt environment

`.claude/settings.json`, `scripts/setup.py`, `scripts/audit.py`, `tools/binaries.toml`, `lefthook.toml`, `.github/workflows/ci.yml`

- The goal is that an agent session finishes requested work with no permission prompts. Every fix below comes from running the gate inside Claude Code's macOS sandbox (2026-12-02) and recording what failed.
- `uv tool install lefthook` writes `~/.local/share/uv`, which the sandbox can't write. lefthook is now a dev dependency, so `uv sync` puts it in `.venv/bin`.
- gitleaks and trivy were "put on PATH" by hand, so a fresh session failed its first commit. `scripts/setup.py` now downloads gitleaks from its GitHub release with `curl`, checks the published sha256, and installs it into `.venv/bin`. The versions live in `tools/binaries.toml`. `curl` uses file-based CA certificates, so it works in the sandbox.
- trivy is gone. On macOS it verifies TLS through the system keychain, which the sandbox blocks (`x509: OSStatus -26276`), and it reads `~/.docker/config.json` credential helpers, which fail too. pip-audit does the same job for a uv project, runs in Python, and works in the sandbox. It audits only runtime dependencies (`uv export --no-dev`): the dev tools carry their own transitive CVEs (semgrep's opentelemetry pins, for example), which don't ship.
- semgrep writes `~/.semgrep` on every run. `SEMGREP_SETTINGS_FILE`, `SEMGREP_LOG_FILE` and `SEMGREP_VERSION_CACHE_PATH` point it at `work/semgrep/`, set in `.claude/settings.json` and in `scripts/gate.py`'s step environment.
- `gh` is listed in `sandbox.excludedCommands`. It fails the same keychain TLS check inside the sandbox, and its allow rules keep it prompt-free outside.
- CI never passed before this change: `aquasecurity/trivy-action@0.28.0` doesn't exist (the tag is `v0.28.0`). `gitleaks/gitleaks-action` also needs a paid license key on organization accounts. CI now runs the same `scripts/setup.py` and binaries as local hooks. Actions are pinned to commit SHAs, the token is read-only, and checkout doesn't persist credentials, so zizmor reports no findings.
- Pushing workflow files with a `gh` OAuth token needs the `workflow` scope; the template's first push lacked it. README lists `gh auth refresh -s workflow` as a one-time host step. Pushing through a git credential that already has the scope works as is.
- The pre-push gates for lockfile and workflow changes used `git diff @{push}`. On a branch's first push `@{push}` doesn't resolve, the diff prints nothing, and the gate passed without running. They now use lefthook's `glob` on its own push-file list.

## Directive enforcement and the fast gate

`enforcement.toml`, `budgets.toml`, `scripts/gate.py`, `scripts/land.py`, `scripts/goal.py`, `goals/check.template.py`, `scripts/hooks/`, `tests/conformance/`, `tests/support/ports.py`, `tests/conftest.py`, `lefthook.toml`, `.github/workflows/ci.yml`, `.claude/settings.json`

- The directives were prose that the template mostly followed but did not check: the gate ran every step one after another, CI and pre-push ran the whole suite on every change, AGENTS.md told agents to bump the major version (against directive 14), and nothing failed when a directive had no enforcement at all. Development directive 03 says prose graduates to code once it is checkable; `enforcement.toml` makes that graduation visible and the conformance suite makes a missing mapping a red gate.
- The gate follows development directive 23 (2026-12-03), whose ground was four finished FRs in another project waiting on 12-minute serial landings. Steps run concurrently, test files run slowest first across one worker per core, and selection is by path rules over the diff, not an import graph, because end-to-end tests drive a built app and import none of the code they cover. Any path no rule names runs the full suite, so a new kind of file can never skip the gate (directive 19). Measured on this template: the serial gate took 4s, the concurrent full gate 3s.
- Landing is batched: ready branches stack on `main` and one gate runs on the merged tree, because a branch's own green run proves it only against the `main` it was cut from (directive 23).
- The hooks live in the project, not in the owner's cross-project tooling, because they call this project's own gate and rules; that tooling keeps the cross-project loops. The guard fails closed: a guard that cannot read its rules denies the call instead of letting it through.
- Goal checkers are written as self-contained files with their configuration embedded, so freezing the file freezes everything it checks; a checker that imported a library from the repo could change under it.
- The pre-push zizmor job runs `--offline`: hooks make no network calls (shift-left rule), and the online audits failed with a 401 in a proxied session, blocking every push that touched a workflow. The online audit is not run anywhere since CI was dropped (see No CI below).

## Tests drop git's repository environment

`tests/conftest.py`, `tests/conformance/test_hooks.py`

- Git runs hooks with repository variables set: a `git push` from a linked worktree exports `GIT_DIR=<repo>/.git/worktrees/<name>` to pre-push, and commit hooks also get `GIT_INDEX_FILE`. The gate inherits them, and so does every test. Tests that `git init` a temporary repo then re-initialised the real repository instead (2026-12-05): `core.bare` became `true` in the shared config, every test commit (`start`) landed on the branch being pushed, and `.git/info/exclude` was missing from the temporary repo, so three hook tests failed only under `git push`. The same gate run by hand was green, and the branch was pushed with `--no-verify`, carrying nine empty commits.
- `tests/conftest.py` removes every name `git rev-parse --local-env-vars` prints before any test runs: git's own list of variables that point at one repository (the set it clears when it enters a submodule). A hand-kept list would miss variables that newer git versions add. Clearing them in the gate instead would leave `pytest` run from any other hook exposed.
- `test_tests_ignore_the_git_environment_of_the_hook_running_them` runs the hook tests in a child pytest with a linked worktree's variables set, then checks that worktree's branch and `core.bare` are untouched.

## No CI: the pre-push hook is the merge gate

`lefthook.toml`, `scripts/pre-push`, `scripts/gate`, `scripts/gate.py`, `scripts/setup.py`, `enforcement.toml`, `.claude/settings.json`, `.github/workflows/ci.yml`, `tests/conformance/test_no_ci.py`

- Development directive 25 (2026-12-06): there is one environment, and every tool runs on the owner's machine or a session VM, so a remote CI run only repeated a check the pusher had already run. The pre-push hook is the gate; a pushed branch has passed it, and `main` moves only through the shared `land`, which runs the same hook on the combined tree with main's ref on stdin.
- The hook is one lefthook job that runs `scripts/gate.py --pre-push`, not one job per tool. Selection (directive 23) is then one decision over the pushed diff, read from the hook's stdin: the remote sha, or `origin/<default>` for a new branch. Every step the manual `ci.yml` lists (sync, setup, gate, `uv lock --check`, gitleaks, semgrep, `scripts/audit.py`, zizmor) is a step of the full plan, and the steps run concurrently, so the last line names a failing step.
- The job runs through `uv run --frozen`, not `.venv/bin/python`: `land` gates in a scratch worktree that has no `.venv` on its first landing. Steps call `uv run --frozen` so no step relocks `uv.lock` while `uv lock --check` reads it; `uv sync --locked` runs first and fails on a stale lock.
- `scripts/setup.py --binaries` installs the pinned binaries without `lefthook install`, which would rewrite the hook script git is running.
- The conformance suite now runs across xdist workers too: 7.1 s serial, 3.6 s with `-n auto`, and it is the longest step after semgrep.
- The tests step runs serially (2026-12-06, quiet machine, load 7): its three files took 1.2 s in one process and 2.5 s with `-n auto --dist loadfile`, which spends more starting workers than it saves. The conformance suite stays on xdist: 3.4 s against 5.8 s serial. Neither is on the critical path; semgrep and the conformance suite are (about 6 s). A project whose test files outgrow one process puts `-n auto --dist loadfile` back.
- gitleaks scans the full history on every full run (0.6 s here), as CI did. zizmor stays `--offline`: the online audits returned 401 through the sandbox's proxy, so they are not run at all now.
- The settings deny list duplicated the guard's rules; the guard (`enforcement.toml`) is now the one list, and it adds what directive 25 asks: `--no-verify` anywhere, `core.hookspath` in any case, and any force push.
- The lefthook job runs `scripts/pre-push`, the shared wrapper that is byte-identical in every repo, and it runs `scripts/gate` (`scripts/gate.py --pre-push`). The wrapper, not the gate, passes a push of only deletes, notes or tags without gating, and on green over a clean HEAD writes `<git common dir>/land/gate/<sha>`, the record `land --auto` reads. An earlier draft did both inside `gate.py`; one shared wrapper keeps the record format the same across repos.
- `scripts/land.py` stays for its `--register` step until the shared `land` takes it over; it still pushes `main` from inside its own process, and the pre-push gate runs on that push instead of refusing it.

## HISTORY.md merges by union (2026-12-07)

`.gitattributes`

- Every change appends a section here, so whenever one in-flight branch landed, the next conflicted in this file and `land` ejected it; force push is denied, so the fix was a rebase under a new branch name. `HISTORY.md merge=union` keeps both sides' lines (development directive 25); two sections appended at once may lose the blank line between them.

## Sessions settle questions instead of asking (2026-12-07)

`.claude/settings.json`, `enforcement.toml`, `tests/conformance/test_autonomy_hooks.py`

- Development directive 26 came from the owner's review of past sessions: most interrupts asked to push, merge or land work already requested, or asked a question whose "(Recommended)" option was then taken.
- The hooks call the shared `autonomy` tool from djdk-inc/development, not a copy in this repo. The weekly miner updates the settled answers there, and every repo reads the same ledger.
- SessionStart installs `land` and `autonomy` with `uv tool install` when either is missing. Before this, `land` was named as the path to `main` here but was not on PATH.

## A stranger can use the template without the owner's toolchain (2026-12-08)

`scripts/hooks/dev_tools.py`, `.claude/settings.json`, `tests/conformance/test_autonomy_hooks.py`, `enforcement.toml`, `README.md`, `AGENTS.md`

- The template is public, and djdk-inc/development, which ships `autonomy` and `land`, is private. Before this, opening the repo in Claude Code ran `uv tool install git+https://github.com/djdk-inc/development` at every SessionStart: an unpinned install of remote code on anyone's machine, and a failed one for everyone without access. The Stop and AskUserQuestion hooks then called a missing `autonomy`.
- All three now go through `scripts/hooks/dev_tools.py`. The install runs only when `TEMPLATE_DEV_TOOLS=1` and a tool is missing, and is pinned to one development commit; a missing `autonomy` or a failed install prints a `dev tools skipped:` line and exits 0, never blocks. The pin moves by editing `DEVELOPMENT`; an already-installed toolchain is never touched.
- The conformance test runs each hook command from `.claude/settings.json` with `autonomy`, `land` and the opt-in absent, and proves the pass-through with a stub `autonomy`; it no longer needs the real tool, so the gate is green for anyone.
- Personal names, private project names and session statistics were cut from the docs; the reasons stay, attributed to the owner or to another project.

## One way to do each job, and no comments anywhere (2026-12-08)

`lefthook.toml`, `pyproject.toml`, `enforcement.toml`, `budgets.toml`, `sgconfig.yml`, `rules/`, `tools/semgrep.yml`, `.github/workflows/ci.yml`, `.github/dependabot.yml`, `scripts/pre-push`, `scripts/gate`, `scripts/gate.py`, `scripts/check.py`, `scripts/release.py`, `scripts/hooks/after_edit.py`, `.claude/settings.json`, `tests/conformance/test_canaries.py`, `tests/conformance/test_frozen_uv.py`, `tests/conformance/test_no_ci.py`

- Removed, each a second way to do a job something else already did:
  - `scripts/land.py`: the shared `land` gates in a scratch tree through the pre-push hook, ejects and bisects, and numbers `FR-NNN` rows in PRODUCT.md (`allocate`), the one step `land.py` was kept for. `land.py` also pushed `main` itself, which the guard denies everywhere else.
  - `rules/no-debug-print.yml`: ruff `T201`.
- Kept as a framework, but not run (owner's call, 2026-12-08):
  - `.github/workflows/ci.yml` stays, manual trigger only, with its job `if: false`, so even a manual dispatch does nothing (directive 25). zizmor stays as its audit and runs only inside that disabled job. The workflow lost its duplicate steps (lock, gitleaks, audit are gate steps) and its `# v4` / `# v5` pin comments; the SHAs still pin `actions/checkout` v4 and `astral-sh/setup-uv` v5.
  - semgrep is the home for governance, policy and taste rules: a rule moves prose → semgrep → ast-grep or ruff, as far down as it can go. Its four security rules had already gone all the way, to ruff `S307` (eval), `S102` (exec), `S602` (subprocess `shell=True`) and `S301` (pickle), proven on a file holding each pattern before they left `tools/semgrep.yml`. The file is now an empty stub (`rules: []`), and the gate adds its step only when the file holds a rule: it was 7.5 s of an 8.2 s full gate, and it reached for `semgrep.dev` even on `semgrep --version` (blocked by the sandbox, 2026-12-08).
- Every Python tool runs as `uv run --frozen`: the lefthook jobs, the hooks, `goal.py` and `release.py`, which now runs `scripts/gate.py --full` instead of its own copy of the step list. `--frozen` never relocks, so no step rewrites `uv.lock` while `uv lock --check` reads it; `uv sync --locked` runs first and is the one place a stale lock fails. gitleaks stays `.venv/bin/gitleaks`: it is a pinned binary, not a Python package.
- Comments are gone from TOML, YAML and Bash too, and their reasons moved here:
  - Pre-commit runs `parallel = false` because ruff check and ruff format both fix and re-stage the same files; in parallel one fix is lost (fresh zero-setup validation, 2026-11-30). Pre-commit stays fast, offline and free of `uv sync`.
  - The pre-push job and `scripts/gate` unset `git rev-parse --local-env-vars` so git calls in the gate's tests do not point at this repository (see Tests drop git's repository environment).
  - `scripts/pre-push` gates when it gets no input at all, so a hand run without stdin is never a silent pass. Its comment-free copy here now differs from the byte-identical wrapper other repos carry; the code is unchanged.
  - Budget numbers change by decision, never to turn a run green. When the development repo adds a directive, `directives_through` rises and the directive gets an entry in `enforcement.toml`, now one inline table per directive.
  - `rules/no-comments.yml` lets a shebang and a Python encoding declaration through; neither is a comment to a reader.
- ast-grep has no TOML grammar, so `scripts/check.py` lexes TOML itself, skipping basic, literal and multi-line strings so a `#` inside a string is not a comment. `#:schema` lines pass because taplo and editors read them.
- `sgconfig.yml` `languageGlobs` match file names, not paths: `scripts/pre-push` never matched, `pre-push` does. The full gate scans with `--no-ignore hidden`, because ast-grep skips hidden folders and `.github/dependabot.yml` was never scanned.
- Lint is two argv steps, `lint` and `format`, so a failure names which, and no step needs a shell.
- The first landing through the shared `land` rewrote PRODUCT.md's example heading `### FR-NNN:` to `### FR-1:`: `land` numbers every line that starts with `FR-NNN`, code fences included. The example now reads `FR-<NNN>`, which its pattern skips. FR-1 stays retired in PRODUCT.md's history, so the first real request lands as FR-2.

## Prose becomes checks (2026-12-08)

`AGENTS.md`, `scripts/check.py`, `scripts/gate.py`, `scripts/hooks/guard.py`, `evals/run.py`, `budgets.toml`, `pyproject.toml`, `enforcement.toml`, `tests/conformance/test_tree_rules.py`, `tests/conformance/test_versioning.py`, `tests/conformance/test_fr_coverage.py`, `tests/conformance/test_canaries.py`, `tests/conformance/test_hooks.py`

- The owner's rule: prose becomes a hook or a toolchain check whenever it can (development directive 03). Every rule in AGENTS.md, README, PRODUCT.md's format section and every `prose_reason` was sorted into checked or prose; AGENTS.md now keeps only the prose and points at the checks.
- `scripts/check.py` holds the tree rules because they read the file list, not the code: config is TOML in one home, `src/` holds code by language, data and archives are never committed, `CLAUDE.md` stays a shim, a derived project replaces every `<Placeholder>`. YAML is allowed only where a tool mandates it (ast-grep, semgrep, GitHub). Data extensions are allowed under `tests/` and `evals/`, where fixtures live; any file over `repo.max_file_bytes` (256 KiB) fails except `uv.lock`.
- Same-change rules run on the pushed range (`check.py --diff base...head`), the same range the gate selects from. A `src/` change needs `PRODUCT.md` or `HISTORY.md`, not only `PRODUCT.md`, because a refactor changes no behavior but still has a reason. An unreadable base fails closed. A version bump alone passes, so `scripts/release.py`'s bump commit is not caught by the docs-only rule.
- CLIs use Typer became ruff `TID251` banning `argparse` and `optparse`; the template's own scripts parse `sys.argv` by hand and are not CLIs a user runs.
- A newly passing eval missing from `evals/baseline.json` now fails `evals/run.py`, so the baseline moves in the same change.
- Still prose, with the reason: reading PRODUCT.md and HISTORY.md first, the order of work (directive 02) and the iteration subset (directive 12) happen inside a session and leave no trace in the tree; which unit tests restate library behavior, and how a conflict is resolved, are judgments.
- semgrep is the middle rung of the policy ladder (development directive 28); its first four rules graduated to ruff. The empty rung costs 0 s: the gate names it `skipped` and adds the step only when `tools/semgrep.yml` holds a rule. `tests/conformance/test_gate_selection.py` runs a one-rule file against an `eval` canary, so the rung is proven to work while empty.

## Nothing in a pushed change identifies the owner (2026-12-08)

`tools/semgrep.yml`, `scripts/gate.py`, `tests/conformance/test_owner_identity.py`, `tests/conformance/test_gate_selection.py`, `enforcement.toml`, `AGENTS.md`, `README.md`

- Ground: the cleanse audit for making this repo public found 20 commits authored with the owner's personal email, and 12 lines across `AGENTS.md`, `HISTORY.md` and `README.md` naming the owner, the owner's machine and private projects. Development directive 15 already forbade it, but no check held it: every one of its bullets was judgment.
- semgrep is the rung (development directive 28): the shapes are known but loose (alternatives over free text in any file type), which is semgrep's `generic` mode. Run over the pre-cleanse tree with the owner's rules, it flagged all 12 lines in about 3 s, including one a `git grep -E '\b'` pass had missed.
- It scans what a push publishes: every changed file, and `work/gate/commits.txt`, the author, committer and message of each pushed commit. semgrep cannot read git metadata itself, so the gate writes it out first and one rule set covers both. A base the clone lacks widens the record to all of `HEAD`, never to nothing.
- A documents-only push used to run nothing; it now runs this scan alone, because documents are where every one of the 12 lines was.
- The public rules hold only shapes that name anyone: a personal mail domain, a home directory. The owner's own identifiers would leak by being listed in a public rule, so they live in `~/.config/semgrep/owner.yml` on the owner's machine. A session without it, such as a cloud VM, still runs the public rules and says `skipped: owner rules`.
- The canaries in `tests/conformance/test_owner_identity.py` build their addresses and paths at run time, so the test file itself passes the full-tree scan.

## Hooks find the repo from their cwd

`.claude/settings.json`, `tests/conformance/test_hooks.py`, `tests/conformance/test_autonomy_hooks.py`

- Every hook ran `cd "$CLAUDE_PROJECT_DIR" && uv run ... scripts/hooks/<hook>.py`. A desktop session started in a scratch folder and then moved into the repo keeps `CLAUDE_PROJECT_DIR` on the scratch folder, so every Bash and edit call failed with `can't open file '<scratch>/scripts/hooks/guard.py'`.
- Each hook now takes the git root of its cwd when that root holds its script, else `CLAUDE_PROJECT_DIR`. The cwd comes first because it follows the session after a directory change; the variable stays as the fallback for a session that moved out of the repo.
- When neither holds the script, the hook prints one line naming the script, both places it looked, and the fix. The guard exits 2, so the call is denied (directive 19). The other hooks exit 1: an exit 2 from the Stop hook would block every stop with no way out.
- The resolver is inline in each command, not a shared script, because a shared script would be lost the same way.

## Interrupts are measured before hooks change (2026-12-08)

`evals/interrupts.py`, `evals/fixtures/interrupts/`, `tests/e2e/test_interrupts.py`

- Ground: the dev system halted on its own hooks. A stale project dir crashed the guard on every tool call, and the directive-26 Stop block forced actions that the auto-mode classifier then denied. Moving the hooks from blocking to steering needs a baseline.
- The eval reads transcripts only. It counts six kinds of interrupt and names the rule that fired for each: guard rule, Stop-hook directive, classifier reason, or the settings deny rule.
- Each kind is recognized by the shape Claude Code writes, not by guessing: `toolDenialKind`, `hook_blocking_error`, `hook_non_blocking_error` and `hook_cancelled` attachments, and the `PreToolUse:<tool> hook error:` prefix. A body that reads as an error (traceback, missing file) is a crash; any other body is a decision.
- A "has been denied" result arrives in a median of 28 ms, so the eval treats it as a deny rule firing, not a person, and matches it to `permissions.deny` in the settings file.
- Excerpts go through the owner rules in `~/.config/semgrep/owner.yml`, the same ones the gate's identity scan uses, so a report never names the owner. Emails, tokens, key assignments and home paths are redacted as well.
- A run's report quotes the owner's own sessions, so it stays outside this public repo; only the eval, its synthetic fixtures and its test are committed.
- The fixtures are synthetic, one session per kind. The redaction test builds its email, token and home path at run time so that the test file passes the identity scan.
## The identity scan reads a record nothing else writes

`scripts/gate.py`, `lefthook.toml`, `tests/conformance/test_owner_identity.py`

- c40b888 landed on main with the owner's name as author and committer, which the owner rules flag. Its push gate and its `land` gate both passed. Building a plan wrote `work/gate/commits.txt` as a side effect, and conformance tests that build plans with no pushed range (`test_gate_selection.py`, `test_no_ci.py`) ran concurrently with the gate's own semgrep step and blanked the record before semgrep read it. The land scratch tree kept the evidence: an empty `commits.txt` beside a green `semgrep.log`.
- Building a plan is now pure. `main` writes the record once, before any step starts.
- A second commit, 86f8e1c, reached a branch's first push with a personal address: same race, since its branch predated the fix and its partial plan ran the conformance step too. Replayed through the fixed gate it is red; a first push (remote sha all zeros) is covered by its own test.
- The commit-time check is a `commit-msg` job (`gate.py --commit-msg`): it scans the pending author, committer (`git var`) and message with the same rules. It is not a pre-commit job because lefthook skips pre-commit jobs when nothing is staged, so an empty commit would pass; `commit-msg` runs for every commit, and `--author` and `-c user.*` reach it through `git var`.
- Known gap: lefthook skips the pre-push job when the push changes no files (a push of only empty commits), with no config key to force it (`--force` is a CLI flag only). `commit-msg` covers the identity of such commits when they are made here; a rebase or cherry-pick that rewrites the committer is not covered.

## Goals replace gates: landed

`goals/land.md`, `goals/test_land.py`, `scripts/pre-push`, `.claude/settings.json`, `scripts/hooks/stop_gate.py`, `enforcement.toml`, `scripts/gate.py`

- The Python hooks interrupted sessions more than they helped. They ran uv and Python on every tool call and stop. One crashed on a stale `CLAUDE_PROJECT_DIR`. They blocked turns over other sessions' worktrees. The interrupts eval measured 0.9 interrupts per session and a self-advance rate of 0.25 over 2026-12-01..08.
- The new pattern: each rule becomes an outcome with a test. The test checks real state and names the next action. Claude runs the actions, steered by a `/goal`. Hooks are plain-shell one-liners that point at the test. Enforcement lives at git: pre-push and `land`. "Landed" is the first rule moved over. The others stay as they are until this pattern has proved itself.
- The test identifies the branch's tip from pre-push's gate record, which now names the branch pushed to. It names the remote ref, not the local one, because git hands pre-push the local ref as it was typed, usually `HEAD`. The first real push recorded `HEAD`. The branch is deleted at the end, so the outcome must still be checkable without it. land's own gate run records `refs/heads/main`, and `land --auto` reads only that the record exists, so the format change breaks neither.
- "On origin/main" means every commit's patch id is there, or a merge of the branch into main would change nothing. Patch ids alone miss squashes and conflicting context. The merge alone fails once main rewrites the same lines later. Either one is enough.
- The test reads git through pygit2 (libgit2) rather than the git CLI: objects, refs, walks, patch ids and in-memory merges, with no output parsing. It does not fetch. In the Bash sandbox libgit2 cannot resolve github.com directly, and with the proxy on, libgit2 1.9.7 segfaults. So the test reads local refs, which `land` (fetch --prune) and `git push` keep current. The cost is that it runs under `uv run` rather than bare `python3`. The hooks stay plain shell.
- The guard's "no push to main" rule moved into pre-push. There it is checked by git for every client, not only for Claude's Bash tool. land skips hooks on its push to main because it has just gated that same commit in its scratch tree, so pre-push allows main only from that tree.
- The Stop hook's cheap check is exact, not a heuristic. While the session stands on its branch, the branch exists, so the outcome cannot hold. The hook nudges once, and `stop_hook_active` lets the next stop through. It no longer runs the gate at stop: the gate runs at push, which is the only point where it decides anything.
- The goal's fixtures live beside the goal and run in the gate (`goals/test_*.py` joins the test selection). This is so a goal and its test change together.
- The tests assert on values, not prose: shas, paths, `gated`, `on_trunk`, the `State` and the exit code. A first version asserted phrases of the printed reason, so rewording a message silently changed what a test pinned. `observe()` collects the facts; `Landing.state` is the only judgment, and it is also the exit code. Adding the missing states (`NO_TRUNK`, `NOT_PUSHED`, `UNGATED`) found a crash on a repo with no commits (an unborn HEAD).
- Nothing names `origin` or `main`. The test, pre-push and the Stop hook all read the trunk from the remote's `HEAD` symref; pygit2's `Branch` objects (`branches.local`, `branches.remote`) replace hand-built ref strings. Gate records name the branch's short name. Two hand-built pieces stay, each because the library has no equivalent: the worktree's `commondir` file (pygit2 has no common-dir accessor) and the test fixtures' clone (`pygit2.clone_repository` is partially untyped in pygit2's stub, so pyright strict rejects it, and the repo has no ignore comments). The fixtures set the remote `HEAD` that clone would have set.
- Every test now asserts values. `scripts/check.py` returns `Failure(rule, path, line, found)` with a `Rule` enum, and its message is built from those fields for the reader. `gate.skipped()` returns `(rung, path)`. Semgrep, ast-grep and ruff canaries read the rule ids from each tool's JSON output. Hook tests parse `permissionDecision` or `decision`, and each denial has a control that differs in one fact (no `.sha256`, a matching hash, no comment). The gate wrapper is tested by the arguments it passes to a fake `uv`. Kept: the interrupts report test asserts that secrets are absent from the redacted text, because that text is the product.
- `scripts/release.py` used to push the trunk itself, which pre-push now refuses. A release now commits the version bump on `release/vX.Y.Z`, pushes that branch through the gate, lands it with `land`, tags the commit land put on the trunk, and deletes the branch. It is cut from any checkout whose `HEAD` is the remote trunk, so it no longer needs a local `main` branch.
- The FR's acceptance tests live in `goals/test_land_acceptance.py`, one per acceptance line, each named by its line, plus a test that PRODUCT.md's lines and the test ids match. They run the real `scripts/pre-push`, the real Stop hook from `.claude/settings.json` and the real `release.py` against pygit2 fixture repos; the conformance copies of those checks were removed. `tests/conformance/test_fr_coverage.py` now counts `goals/` as evidence. The zero-interrupt line is tested by its proxy: no command the `/goal` line or the test's next actions name is denied by the guard; the real run is the proof.
- The FR "Work is merged and landed" is done: each of its six acceptance tests passes on the full gate, and this branch landed through `land` as one merge commit.

## The toolchain review's findings are one FR with a test per line

`tests/e2e/test_fr_2_toolchain.py`, `PRODUCT.md` (FR-2)

- The 2026-12-08 review asked four things of the template: why comments remained, whether the development directives had become checks, whether git and Claude hooks covered pushing and landing, and whether ruff, ast-grep and uv ran in the gate. The fixes landed across several branches (comment rules for Bash, YAML and TOML; `uv run --frozen` everywhere; the directive map in `enforcement.toml`), and nothing proved them together. FR-2 states each finding as an acceptance line; each test's id is its line, `FR-2: <acceptance line>`, as in FR-3.
- The tests run the real tools, not their config: ast-grep and `scripts/check.py` on planted files, `scripts/pre-push` with a stub `uv` that exits red or green, `scripts/pre-push` in a scratch repo for the push-to-main refusal (that refusal moved from `guard.py` to pre-push with FR-3), and the steps `gate.full_plan` builds. A test that read config would pass on a rule nothing runs.
- The behavior was in place before the tests were written, so they could not be pushed red: the pre-push gate runs them and refuses a red branch. Run against the pre-review tree (87b9b88), 4 of the 9 fail: Bash, YAML and TOML comments pass the checkers, and the gate runs a Python tool without `--frozen`.
- `test_every_fr_2_acceptance_line_in_product_md_has_a_test` ties the test file to the FR text, so an acceptance line edited in PRODUCT.md without its test fails the suite.
- FR-2 first landed as four linear commits, so no one commit reverted it. It was unlanded and re-landed as one merge commit; reverting that merge takes FR-2 back to in progress.
- Checked as a project made from the template would use it: a fresh clone with a local bare remote refused a commit with Python and YAML comments, refused a push of a `src/` change with no PRODUCT.md or HISTORY.md line, and pushed the same change green once PRODUCT.md described it.
- The owner accepted FR-2 as done without failing tests pushed first. The behavior predated the tests, and the pre-push gate refuses a red push, so the board's old "commit and push them" step could not be met. in-flight v0.16.1 rewords that step: commit the failing tests before the fix, push them with it.

## Hook stubs run lefthook through uv (2026-12-10)

`lefthook.toml`, `scripts/setup.py`, `tests/e2e/test_fr_4_hooks.py`, `PRODUCT.md` (FR-4)

- Every worktree shares `.git/hooks`. lefthook re-installs the stubs whenever a checkout's config checksum differs from `.git/info/lefthook.checksum`, and a stub written without the `lefthook` key hard-codes the installing checkout's `.venv` lefthook path. The stubs found on 2026-12-10 named `template-py-worktrees/fr-2-unit/.venv/...`, a deleted worktree, so hooks fell back to whatever `lefthook` was on `PATH` (a global 2.3.2, not the pinned 2.2.4). Where no lefthook was on `PATH` (a GUI git client, a minimal agent shell), the stub printed `Can't find lefthook in PATH` and exited 0: the pre-push gate passed without running.
- The top-level `lefthook = "uv run --frozen --quiet lefthook"` makes every stub call the pinned lefthook from the checkout git runs the hook in, whichever checkout installed it. The stub's other branches stay but are unreachable. Without `uv` on `PATH` the stub exits 127, so a missing tool refuses the commit or push instead of skipping it.
- `.venv/bin/lefthook` was the other candidate. It fails a fresh `git worktree add`: post-checkout runs before the new tree has a `.venv`, and `scripts/worktree.py` treats the non-zero exit as a failed add. `uv run --frozen` builds the venv on first use.
- `scripts/setup.py` deletes git's `*.sample` hooks before `lefthook install`, so the hooks directory holds only what `lefthook.toml` names. It deletes nothing else: `land` reads an optional `land-stacked` hook from the same directory.
- The tests reproduce the failure as it happened: stubs installed from a second worktree that is then deleted. Run against main's `lefthook.toml` and `setup.py`, all three FR-4 tests fail; checking those files out also showed the flip itself, as post-checkout re-synced the shared stubs from the older config.

## FR status carries its PR and its eval (2026-12-12)

`PRODUCT.md`, `tests/conformance/test_fr_coverage.py`

- Development directive 31: an FR is `open` or `done`, and `done` only when its `PR:` and `Eval:` links both exist. A status with nothing behind it was a claim a reader could not check.
- The four-way `proposed | in progress | done | dropped` became `open | done`, with `open (partly done: <one line>)` for a half-built request; the conformance test now fails a `done` FR with no PR or eval. FR-2 to FR-4 landed as merge commits, not PRs, so their `PR:` links point at those commits.
## FRs are outcomes on a user workflow (2026-12-12)

`PRODUCT.md`, `AGENTS.md`

- The owner's ask: an FR reads as the state the user ends in, and each FR hangs on a user workflow whose diagram carries the data between steps, so a user or developer sees at a glance how the journey reaches its outcomes.
- The diagrams are Mermaid because GitHub renders it in place; a picture file would drift from the text beside it.

## Every dependency comes from one approved set (FR-3 of djdk-inc/development)

- The full gate runs `mirror check .`, which refuses any lock entry outside development's approved set (`mirror/approved.jsonl`); requests 2.34.2 and semgrep 1.188.0 bumped for their advisories. mcp and wcmatch stay where semgrep pins them, accepted with reasons in the approved set.

## Permissions are narrow rules, replayed (FR-19 and FR-20 of djdk-inc/development)

`.claude/settings.json`, `scripts/permits.py`, `tests/conformance/permissions.toml`, `tests/conformance/test_permissions.py`, `CLAUDE.md`, `scripts/check.py`

- The old allow list was `Bash(uv *)`, `Bash(git *)` and `Bash(.venv/bin/*)`. Each grants arbitrary code, and auto mode drops such rules, so auto-mode sessions met the reviewer on every routine step while manual sessions allowed far more than the work needs. There were no deny rules.
- Now each routine step has its own rule, risky steps have deny rules, and new dependencies and settings edits ask. `uv run --frozen <tool>` rules still fall to the auto-mode reviewer, as auto mode does for every package-manager run rule.
- The reviewer reads CLAUDE.md, not files it only names, so CLAUDE.md became `@AGENTS.md`, an import: the reviewer now sees the repo's rules. What the owner authorizes in auto mode is the owner's to write, in their own settings; a session writing it into a file its reviewer reads was refused, and that is the right line.
- `scripts/permits.py` models Claude Code's matching (deny, then ask, then allow; compound commands split; `$()` searched; wrappers and env assignments stripped; read-only commands pass) so a rule change is tested before a session meets it. The real matcher is the truth: a case the model gets wrong is fixed in the model.
- A blind clean room (one agent judging each command from Claude Code's docs, another judging against the FR) agreed with the model on 32 random commands but found bypasses through allowed rules: `--upload-pack`, `--receive-pack` and `rebase --exec` run code, `log --output` writes any file, `git push *` reached main, `gh pr merge *` took `--admin` and `-R`, `gh api …/actions/*` took POST. So pushes are allowed only to `work/*`, `claude/*` and `HEAD`, those flags are denied, and every deny and ask rule must turn some case red when removed (`test_every_deny_and_ask_rule_turns_a_case_red_when_removed`), so no rule sits untested.

## Every FR names where it runs and what only the owner can give (FR-22 to FR-25 of djdk-inc/development)

`PRODUCT.md`, `scripts/gate.py`, `pyproject.toml`

- Many FRs across the owner's projects ended at "needs the owner" because their live eval needed a login, key or device that nobody planned for at workshop time. The FR block now names its `Substrate:` and its `Owner inputs:` up front, and the project collects every owner input in one numbered `## Owner inputs` list, so the asks are known before the build starts.
- Two evals per FR: `Eval:` runs on recorded fixtures in any cloud session, so the build never waits on the owner; `Live eval:` runs against the real system, read-only first, once the inputs are given.
- `frlint` lives in djdk-inc/development, not here, so every project checks the same contract; the gate runs it whenever `PRODUCT.md` changes and in the full plan. Gaps that predate the contract sit in `[tool.frlint] known`: a new gap fails, a fixed one must leave the list. A project derived from this template clears that list when it replaces the template's FRs.
- The field is named "Owner inputs", not after a person, because this template never names its owner (directive 15).
## Fan-out manifest, device leases and the Mac job queue (development directives 41 to 43, FR-27 to FR-29, 2026-12-13)

`AGENTS.md`, `.claude/skills/fanout/SKILL.md`

- The owner asked for structural fixes to fan-out, to the shared Mac clobbering, and to the permission cards every coordinator-to-Mac message raised. The tools live in djdk-inc/development (`fanout manifest`, `lease`, `macjob`); a project carries only the rules and the skill that drives them.
- The old Mac-scarce rule said to split only where truly independent; directive 33 was amended the same night to fan out every independent group, so the rule now points at the manifest instead.
- No `macjobs.toml` ships in the template: a project opts in to Mac jobs by naming its own entries on main.

## One FR group per branch (directive 44 of djdk-inc/development)

`scripts/gate.py`, `pyproject.toml`, `PRODUCT.md`, `AGENTS.md`

- On 2026-12-13 a groceries session carried six FRs as one stacked branch: every review finding meant rebasing the stack, and one clean room at the end found about 15 issues, so every FR waited on one long fix loop. A branch now builds one FR group, set on main with `Group:`, and lands on its own after its own clean room.
- `frgroup` lives in djdk-inc/development, like `frlint`, so every project checks the same rule; the gate keeps the pre-push lines in `work/gate/pushed.txt` so each pushed branch is checked by the name it lands under, and runs it on documents-only pushes too, since a regroup is a documents change.
- Branches open at the rollout are exempt by name on main; a branch cannot exempt itself, because the list is read from main.
- The fourth blind judge (2026-12-13, five new seeds) found 18. The worst: a build whose constant support address changed still passed, because replay could only see that a fresh placeholder stood where the trace had one; and an unchanged build failed when a learned name word also appeared in plain data. Traces now carry a keyed hash of each placeholder's value (the key stays on the machine, never in the trace), and replay matches a build's own placeholder to the trace's only when the hashes agree. Also: names under other `…_name` keys and more people keys, national phone formats, codes on the next line or in HTML, European addresses, house-number ranges and parts, postal codes, NFC, URL-encoded, lowercase and initial forms of learned names, spaced SSNs, card numbers stored as whole numbers and URL passwords are redacted; payment object ids and lowercase tokens are kept; one phone in two formats is one placeholder; replay never imports a module named in a trace and a build that exits at import is FAIL; more type damage is not replayable; `report` counts unreadable files; and mining with two runs of one name stops before deleting old cases.
- The fifth blind judge (2026-12-13, five new seeds) found 14. The worst: names in other scripts and with accents (`Łukasz`, `Иван`) were kept; a code after an earlier placeholder was kept; a `+` in an email inside a URL leaked and made the unchanged build fail; an address's spacing changed between record and replay so the unchanged build failed; and a mined run's label leaked phones and email local parts. All fixed. Also: codes in more languages, Japanese, Polish and Brazilian addresses and their postcode remnants, card expiry and CVV, IBAN, NI, SIN, passport, routing and account numbers, birth dates and Russian phones are redacted; a negative trace that now fails earlier is FAIL; `report` groups reasons that differ only by placeholder number. A build that only changes a value's case is not caught, and docs/traces.md says so.
- The sixth blind judge (2026-12-13, five new seeds) found 11. The worst: reads, calls and the clock were kept as three lists, so a build that read a typed code before sending it still passed; one card got two placeholders when one key held it spaced and another normalized; and a customer surname that is also a word (`Price`, `Page`) renamed JSON keys and query parameters, so an unchanged build failed. Each entry now carries `step` and replay checks the run's one order; cards normalize to digits; identifier keys are kept and lowercase name words match only outside identifiers, parameter names and paths. Also: keyword SSNs, passwords in JSON text and env style, `address1`/`line1`/`street1`, lowercase names under name keys and lowercase numbered streets are redacted; order numbers are not phones; a negative trace that skips a recorded read and then succeeds is FAIL; and a conformance test now runs the evals on a changed trace and expects them to fail. Splitting a value at a character its placeholder lacks is a documented limit. Rechecked on its own seeds and harness: every unchanged trace passes, every planted change but the documented split fails, and names in Vietnamese and other extended Latin letters are now learned from mined run names.
- The seventh blind judge (2026-12-13, clinic and invoicing data, five new seeds) found 10. The worst: a full address in a memo became one placeholder, so the same address built from a record's `line1`, `city`, `state` and `zip` no longer matched and an unchanged build failed. Text addresses now split like records: street and ZIP get placeholders, city and state stay. Also: more people keys (`provider`, `clinician` and the like) and `…_by` keys, bank account and routing numbers, driver's licences after a keyword, `pw:` and other password phrasings, 7-digit local phones after `call`, and CJK names next to other characters are redacted; titles are not learned as names; IBANs need a valid checksum; a code word in the next sentence no longer makes a ZIP a code; a negative trace that crashes before the trace's clock read is FAIL; and conformance now runs a trace and checks it is written, has its reads and is redacted.
- The eighth blind judge (2026-12-13, travel booking and payroll, five new seeds) found 10. The worst: a verification code before a card in a note read across its own placeholder into the card, leaving 8 card digits and failing an unchanged build; and a negative trace with an extra read or call before the same failure replayed as CHANGED. A code keyword now reads one code and stops at a sentence end, and an extra step counts as getting further only after every recorded read, call and clock read. Also: HR and travel people keys, GDS names, travel documents and loyalty numbers, `acct`, `pass` beside a user, secrets after `client_secret=`, UK and Indian addresses, Diners cards, Indian mobiles and regional ids are redacted; ids under people keys and booking codes stay; keywords match whole words only; conformance runs main and checks its trace; replay of a missing folder exits 2.
- Replaying every trace took too long and too many tokens (the owner, 2026-12-13: "Let's not do the full trace replay… Sample 1-2 from them", then "make it default"). `traces replay` now runs a random sample of 2 by default; `--all` replays the whole corpus. The evals' own fixture replay still runs every trace, since it holds one.

## Every install is pinned (security-infrastructure FR-14 and FR-15, 2026-12-13)

- Supply chain (security-infrastructure FR-14, FR-15, 2026-12-13): every install of djdk-inc/development (the gate's missing-tool hints, the preflight SessionStart hook, the fanout skill) now names commit 6c1953a7 instead of the moving default branch, so a push to development can no longer change what runs here.
- The full gate runs `mirror pins .` beside `mirror check .`: it fails on any unlocked install, image not pinned by digest or Action not pinned to a commit SHA. The permission replay cases name banned installs as test input, so `[tool.pins.skip]` skips those two files with that reason.

## Supply chain round 2 (security-infrastructure FR-14, FR-15, FR-16, 2026-12-13)

- Supply chain round 2 (security-infrastructure FR-14, FR-15, FR-16, 2026-12-13): every install of djdk-inc/development, the SessionStart dev-tools hook included, names commit 12307245, whose `mirror` catches about 30 more unpinned forms.
- `mirror check .` and `mirror pins .` now run on every push, documents-only and test-only included, like `frgroup`: a banned install in a README fence or a test no longer lands green.
- `.github/dependabot.yml` gave every ecosystem (uv, github-actions) a 7-day cooldown and one patch-and-minor group; the owner chose Dependabot over Renovate. The cooldown was removed on 2026-12-22 (see the last entry).

## FR workshop template (development directive 46, 2026-12-13)

- The owner approved a new FR template and a workshop-first review (2026-12-13): PRODUCT.md's Format section now holds it, with grounding of every noun and verb after scope and a review loop with the owner, on the FR and then on its evals, until both sign off. No build starts before that. Older FRs keep the list form.
- Every install of djdk-inc/development names commit 96461f30, whose `frlint` reads the template's shape (statuses workshopped and building, Dependencies in place of Substrate and Owner inputs) and whose `preflight` tells a cloud session that no setup script ran in the exact command to run (development FR-2).

## Development pin fast-forward (2026-12-14)

- Every install of djdk-inc/development names commit 77054a75, development's head and the commit its own preflight pins, so a session's gate and its start-up check run the same tools; this `frlint` also reads PRODUCT/ folders (development directive 46).

## One FR, one branch, one session (development directives 33, 41, 44, 2026-12-14)

- The owner settled the unit of work (2026-12-14): one FR, one branch, one session, everywhere. AGENTS.md, the `fanout` skill and PRODUCT.md's format no longer speak of FR groups: the manifest has one entry per FR, a new FR carries no `Group:` line (so `frgroup` holds a branch to that one FR), and a dependent FR waits through `Depends:` instead of sharing a session.

## One FR format (development directive 46, 2026-12-14)

- The owner chose the newest FR format as the only one (2026-12-14): a new FR is a `PRODUCT/FR-<n>/` folder whose page is HTML, copied from `docs/FR_TEMPLATE.html`, with status OPEN, IN PROGRESS or RESOLVED. The PRODUCT.md template with `open | workshopped | building | done` is gone. The FRs already in PRODUCT.md keep the list form; migrating them was punted.
- The gate runs `frlint --check` in place of `frlint PRODUCT.md`, on any change to PRODUCT.md or PRODUCT/, so the folder's pages and its index are checked too.

## uv run --locked (2026-12-14)

- Every `uv run` is `uv run --locked`, not `--frozen` (the owner, 2026-12-14): `--frozen` used uv.lock as it stood without checking it, so a pyproject.toml edit that left the lock stale still ran; `--locked` stops on a stale lock. `tests/conformance/test_locked_uv.py` (was `test_frozen_uv.py`) fails any `uv run` without it, `--frozen` included. Recorded fixtures under `evals/fixtures/` keep the commands they recorded.

## The guard is gone (2026-12-13)

- DK removed the PreToolUse guard: `scripts/hooks/guard.py`, its `enforcement.toml` rules and tests, and preflight's `--guard`. Preflight only reports; the pre-push gate and `land` stay the merge gate.
- `allow` is plain `Bash`, `Edit` and `Write`. The deny and ask lists stay; `tests/conformance/permissions.toml` keeps only deny and ask cases.
- Every Claude Code hook went too: `scripts/hooks/`, the SessionStart preflight and setup hooks, the land Stop nudge, the hook tests, and the `autonomy`, `fanout` and `preflight` entries in `devtools/paved.toml`. Run `preflight` by hand; `scripts/setup.py` installs the pre-push gate when run.
- The gate's custom process checks went with them: `mirror check`, `mirror pins`, `frlint`, `frgroup`, the semgrep identity and owner rules, the devtools gate step and the commit-msg identity hook. Lefthook and its tooling checks stay: ruff, pyright, ast-grep, gitleaks, the tests and evals.

## All of Ruff's S rules are on (2026-12-14)

- DK prefers Ruff rules to another tool: `select` has `S` in place of S102, S301, S307 and S602. S603 and S607 are ignored everywhere, because every subprocess call here is a fixed argument list to git, gh, uv or ruff with no shell. S101 is ignored in tests, evals, goals and PRODUCT evals, where assert is the check; the few other per-file ignores are in `pyproject.toml`. Same change as security-infrastructure b2a5720.

## FR-RUN records: the flow writes what the lifecycle evals read (2026-12-14)

- `scripts/fr_run.py start` prints the FR branch, origin/main's sha and whether the branch is on GitHub; `scripts/setup.py` runs it on a `work/fr-` branch. `fr_run.py cleanup` prints the PRODUCT tree and the intermediate paths before cleanup deletes anything. Both print `FR-RUN` lines into the session transcript, so the lifecycle evals read their inputs from the run itself. Same change as security-infrastructure 2112549.

## `fr_run.py cleanup` also records commits and pushes (2026-12-14)

- It prints one `FR-RUN commit <sha> on_origin=<yes|no> lag=<seconds|none>` line per commit of the FR branch and an `FR-RUN main local=<sha> origin=<sha>` line, so an eval can grade push-every-commit from a real run's transcript. Same change as security-infrastructure.

## FR-28: setup installs the whole toolchain; land publishes its gate record to GitHub (2026-12-15)

- A real cloud run graded FR28 1 of 4: `secrets` was not on PATH, the dev tools were missing, and the FR branch was made by hand. `setup.sh` now pins and installs `secrets` (registry `secrets:0.1.0`) into `$PREFLIGHT_BIN` and links every devtools command there too, so a fresh `bash -lc` finds them. The FR branch may be passed as the first argument (`setup.sh work/fr-<n>-<slug>`) when the start card cannot set `FR_BRANCH`; `FR_BRANCH` still wins. devtools is 0.2.1.
- After `land` moves main it adds a git note on the landed commit in `refs/notes/land-gate` ("land gate green: <sha> on <base>") and pushes it, so a cloud container can check that main moved through `land` by reading GitHub instead of the Mac's `.git/land/gate`. A note that cannot be pushed is reported and never undoes the landing.

## FR-28: the land gate record is a branch commit, not a note (2026-12-15)

- Fork (decided, logged): the first real cloud run's GitHub token got HTTP 403 pushing `refs/notes/land-gate` and deleting a branch, but could push branches. `land` now appends an empty-tree commit "land gate green: <sha> on <base>" to a `land-gate` branch (fast-forward push, no deletes), instead of a git note. devtools 0.2.2. A branch the token can write is the one record a cloud session can both write and a grader can read from GitHub.

## land runs the gate once (2026-12-15)

- Owner's words: "Land runs the gate once, not a second time inside land." In groceries the second run cost about 7 minutes per landing. `land` now skips its own gate run when the batch head is the exact sha on `origin/<branch>` (every tip fast-forwarded, no cherry-pick, no `land-stacked` or allocation commit) and the pre-push hook's record `<git common dir>/land/gate/<head>` exists; it prints the record and runs nothing. Any other case, and bisection, gates as before. No FR folder yet: the number and its eval come from the workshop (directive 46), not from this change. devtools 0.2.3.

## traces: an unmerged branch's traces are listed, not scored (2026-12-15)

- Groceries' live evals on a feature branch recorded cases into the shared corpus; the next branch's pre-push gate replayed them against code without that branch's changes and went red at least 7 times. Each trace now records the full `commit` it was recorded at; replay lists a trace whose commit is not an ancestor of the build's HEAD as not replayable (`recorded at <sha10>, which this build does not contain (an unmerged branch)`), memoized per commit. Version bumps alone did not catch a behaviour change made without one.
- Git hooks export `GIT_DIR`, `GIT_INDEX_FILE` and `GIT_WORK_TREE`; a `git -C <tmpdir>` run from inside the gate then hit the real repo and set `core.bare = true` in its `.git/config`. The traces library runs `git` with every `GIT_*` variable stripped, and `scripts/pre-push` clears git's local env vars before it runs the gate.
## landq: one landing-queue runner for every project (2026-12-15)

- Owner's words: "Run the landing queue under launchd (or similar), not as a background job of this Claude process, so it survives restarts. Have it log loudly when adb loses the device." and, 2026-12-16, make device waits fail fast and report once. In groceries the queue was a background job of a Claude process; it died with it and two finished FRs sat unlanded about 9 hours, and a Pixel that dropped off USB held the queue silently for hours. Groceries' bash runner fixed it locally; the logic now lives once in `devtools/landq/` and each repo's `[tool.landq]` carries only `skip_live`, `sync` and the device. Forks (decided): a device that is not ready is one STATUS line, one log line, one notification and one stderr line, then silent polling every 15 s, instead of groceries' repeating log lines; one outage notifies once even when it began mid-eval; a failed branch no longer stops the queue (the queue has no dependencies beyond rebase order); the push is `--force-with-lease` because the branch was just rebased. FR-31. devtools 0.2.4.

## just is the front door (2026-12-21)

- Files: `justfile`, `tools/binaries.toml`, `scripts/setup.py`, `tests/conformance/test_justfile.py`.
- Owner's words: "I typically want tests, releases, etc. to be run through the stack specific build tool, and then just invoked with just. just should not be doing any complicated anything ... same across stacks for invocation, but for each stack, the code might be a little different." Development directive 49. Why: eavesdropper's `scripts/swift.py` was a hand-written build graph; an agent asked "how do I build or test this?" had no one answer across repos.
- Decided: `just build`, `just test`, `just release` are the same names in every stack; here each is one `uv run --locked python scripts/...` call. `just` is pinned in `tools/binaries.toml` (sha256 from the release's `SHA256SUMS`) and installs to `~/.local/bin`, not `.venv/bin`, so it is on PATH in a fresh shell without activating a venv (`dir = "user"`). The conformance test holds the three recipes to one call, no pipes, conditionals or loops.


## Installing devtools on the Mac, and FR numbers

`devtools/README.md`, `devtools/land/__init__.py`

- `scripts/hooks/dev_tools.py install` no longer exists; the Mac installs with `uv tool install --force --reinstall <checkout>/devtools`, the cloud with `setup:current` (`devtools/publish-setup.sh`). The README says so; older entries above describe the removed script as it was.
- `land` takes the next FR number above the highest of: PRODUCT.md history, FR rows and `PRODUCT/FR-<n>/` paths in the branch, and the same in the remote main's tree. A pilot's `FR-NNN` would have become FR-26 while `PRODUCT/FR-26` existed because only PRODUCT.md was read.

## Deterministic FR setup (2026-12-21)

`devtools/frsetup/`, `run-policy.toml`, `justfile`

- Ground: the 2026-12-22 trace review: permission prompts and blocked commands were most of a week's interrupts, and each run rediscovered what it needed. What a run needs is checkable before any model runs, so it is code.
- Fork (decided): the tool is a devtools command, not a `scripts/` file: a repo on the baseline package carries no `scripts/`, and `land` already reaches it the same way.
- Fork (decided): the replay is `scripts/permits.py` itself, linked into the package, so the gate's permission verdicts and the contract's cannot differ.
- Fork (decided): secret and sign-in probes run the real read and discard its output unread; a metadata call would not prove the value can be read.
- Fork (decided): wheels come from Artifact Registry unless the contract names another index and says why; the lock must name that one index and no other.\n\n## 2026-12-21: no deny rules in the repo settings\n\nOwner: cloud sessions are disposable, so nothing in them should stop a run. The deny list moved to `docs/mac-settings.json` for the Mac's user settings. `macjob` prompt jobs read main's repo settings, so on the Mac they are covered only once that list is in `~/.claude/settings.json`.\n

## No package cooldown (2026-12-22)
- Owner's words (voice, 2026-12-22): "tear out the cooldown entirely and just replace it with ... the latest stable, scanned, approved, healthy ... package. So instead of trying to always hit the top of the latest packages, we just get whatever is ... last approved and healthy."
- Why: the 7-day hold was never his rule. It entered FR-4 under a Dec 13 source that did not say it, moved here with e99ccbd, and its `--override` made every hold a question for him (the speech and Playwright approvals).
- Decided: `mirror promote` checks served, yanked, advisory, malware and lock hash only, and has no `--days` and no `--override`; the resolver (uv, bun) picks the newest stable version and a refused one is excluded and relocked. The Dependabot checker (`mirror/dependabot.py`) is gone with the cooldown it enforced. `.github/dependabot.yml` keeps no cooldown and still opens version-bump PRs (owner, voice: "it should, regularly update"); each bump's lock passes `mirror promote` before it lands.

## No autonomy hook (2026-12-22)
- Owner's words (voice, 2026-12-22): "Also get rid of the hook and anything to do with that."
- Removed: `autonomy hook stop|ask` (`autonomy/hooks.py`), its ledger `autonomy/decisions.toml`, its case set `autonomy/cases.toml`, the weekly miner brief `autonomy/WEEKLY.md` that fed the ledger, and the digest's "Hook replay" section. `autonomy extract` and `autonomy digest` stay for the policy ladder (directive 28). The ledger's text is in git history only, as reference: it was never approved. Settled answers will go into a run's setup contract by tooling.

## No accepted advisories (2026-12-22)
- Owner's words (voice, 2026-12-22): "I want them fixed. So, upgraded to a stable version. That is. Secure, etc." His rule for every security finding: upgrade to the fixed stable version; if no fix exists and it is a real risk, pull the package at once and tell him. Never ignore or accept.
- Removed: `accepted` on approved versions, `mirror seed --accept`, and the scan's accepted-advisory skip. `mirror scan` now names every advisory with "upgrade to the fixed version, or pull it".
- mcp 1.29.0 and wcmatch 8.5.2 were pulled. semgrep 1.188.0 to 1.190.0 all pin `mcp==1.29.0` and `wcmatch~=8.3`, so devtools overrides them (`[tool.uv] override-dependencies`): mcp 1.30.0 (mcp 2 renames FastMCP, which semgrep imports) and wcmatch 13.0.2. semgrep 1.188.0 starts with both. `mirror promote` approved the new closure with no human step.

## The eight decision answers, set at setup (2026-12-22)
- Owner (voice, 2026-12-22) settled eight kinds of decision that sessions had stopped to ask him, and asked that each be written in prose and carried by the toolchain: "Okay. Build it."
- `run-policy.toml` `[decisions]` replaces `[forks]` (he asked for "decisions", never "forks"); its `[[decision]]` rows hold the eight answers. `frsetup` refuses a policy missing any of the eight and prints each into the run's contract. AGENTS.md states the same eight. No Claude hook carries them.
- `FR_<n>_CONTRACT.toml` now needs `signed_off` (who signed the FR off in its workshop, and when): `just contract` refuses an FR that was not workshopped (decision 8).
- Already in the toolchain: `land --auto` deletes the landed branch on GitHub as well as locally (decision 3); the cloud token's refusal of that delete is reported, not fatal. `frlint --check` in the gate holds the PRODUCT index to the FR pages (decision 7).
- Not built: soft scope in `land` (auto mode refused the change on 2026-12-22; the owner left the refusal standing).


## Scope is soft in land (2026-12-22)
- Owner (2026-12-22, in the FR33 thread): "Soft scope change to land is fine." `land` names a branch that builds more than one FR group and lands it anyway; nothing refuses a merge for scope. The pre-push `frgroup` check is unchanged where a repo runs it.

## Approvals live in the repo (2026-12-22)
- Owner (voice, 2026-12-22): package approval is a check result, never a question. Before this, a new package needed a write to template-py's shipped `approved.jsonl`, a land there and a new devtools release, from a session in another repo, so it was handed to the owner (the speech and Playwright approvals).
- `mirror promote LOCK...` with no `--approved` now writes the versions it approves to the repo's own `mirror-approved.jsonl`, committed with the lock; `mirror check` reads the shipped set plus that file. `--approved PATH` keeps the old behaviour for the shipped set.
- `frgroup` itself now only names a branch that builds more than one FR group, or none: its exit stays 0, so a repo whose pre-push runs it (groceries, medbot) no longer refuses a push for scope. It still fails closed when it cannot find main.

## Setup applies the standard GitHub repo settings (2026-12-22, FR33)

`scripts/repo_settings.py`, `scripts/setup.py`

- Why: GitHub has no organization default for these, so a new repo starts without them. Setup converges a djdk-inc repo to the settings the existing ones share, plus `delete_branch_on_merge` and `allow_auto_merge`.
- It never fails setup: with no admin login it says the settings were not applied, and it names any setting GitHub did not accept. GitHub ignores `allow_auto_merge` on the org's private repos.
- Not applied, because the existing repos differ: wiki, and whether Actions is on.

## Setup installs the current devtools (2026-12-22, FR33)

`scripts/setup.py`

- Why: a Mac session ran an installed devtools older than main, which refused what main allows.
- Every full setup reinstalls devtools from template-py main, after the hooks. A failed install fails setup. The gate's `--binaries` setup does not install it.
- Not covered: the cloud setup script (`devtools/setup.sh`) still installs its sha256-pinned wheel afterwards, and repos on the baseline package do not run this step.

## Cloud devtools floats on main (2026-12-22, FR33)

`devtools/setup.sh`, `devtools/publish-devtools.sh`

- Why: the cloud script installed a sha256-pinned 0.2.7 over whatever setup had installed. David: devtools always floats on latest.
- It installs from template-py main. The last published wheel is the fallback when GitHub is unreachable, and that run is named red.
- Only devtools lost its pin; it runs whatever main holds. Its dependency `pyyaml` stays pinned, installed first, and devtools installs with `--no-deps`.

## A flagged package is fixed, not reported (2026-12-22)

- Owner's call: a security warning that reaches a person means the automation failed. `devtools/remedy` upgrades to a fixed stable version, overriding a parent's pin, and with no fix removes the package or the tool that pulls it in and records it in `security-escalations.toml`.
- It runs where work already passes, so no repo adds a step: `land` on the tree it is about to gate, and `mirror check` in every gate. The gate commits the fix on a work branch; `land` carries it to main.
- A removed tool keeps the gate red while the code or gate files still name it, because `uv run <tool>` would otherwise find a copy on PATH and pass.
- `scripts/audit.py` runs `remedy` over the whole lock. It replaces pip-audit, which read runtime dependencies only, so a flagged dev tool went unseen.
- pillow 13.0.0 (GHSA-rr9w-vmjp-9cg9) left the approved set.
- One limit: in a gate whose own audit step reads the lock while `mirror check` is rewriting it, that run can be red once; the next is green.
