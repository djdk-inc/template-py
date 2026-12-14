# Project instructions

The agent brief for this repo. Rules that code can check live in code; this file keeps only the rest. `enforcement.toml` maps each development directive ([djdk-inc/development](https://github.com/djdk-inc/development), the owner's private rules, prose only; optional) to its check, or to the reason it is still prose. The reasons behind the code live in `HISTORY.md`.

## What this project is

<One paragraph: what the project does, who it is for, and where it runs. The product truth lives in `PRODUCT.md`.>

## Prose rules

- Read `PRODUCT.md` and `HISTORY.md` before changing behavior.
- Names and structure carry the meaning. A reason that would have been a comment goes in `HISTORY.md`.
- A default config may ship; the user's own config lives outside the repo and overrides it.
- A merge conflict goes back to the workstream that owns it; never resolve it by taking another workstream's files.
- Keep end-to-end tests that drive the project as a user does. A unit test covers non-obvious pure logic only; delete tests that restate config, constants or library behavior.
- A feature request is an outcome: word it as the state the user ends in ("When <trigger>, <who> ends up with <result>"), never as work or code. Tag it with the user workflow it belongs to, and keep that workflow's diagram in `PRODUCT.md` → User workflows current: steps tagged with their FRs, edges labeled with the data they carry, so anyone can see how the journey starts, ends, and reaches each outcome.
- Every user-reported bug becomes a test or eval case that fails before the fix.
- Tests assert ground truth: exit codes, shas, refs, paths, files, parsed values and side effects. Never a phrase of a message, log or description; a message is for its reader.
- Delete `tests/rendering/` and its `rendering` marker if the project has no rendered surface.
- Never replace a published release artifact.
- No orphaned or standalone processes: the project runs as one root app that starts and owns every worker, and a scheduler (launchd, cron) starts only that root app, so permissions flow down one hierarchy (development directive 32).
- The Mac is scarce: development, testing, feature updates and FRs run in cloud sessions by default, the Mac only for steps that can't (login walls, phone or Mobilerun, Mac apps); one FR, one branch, one session: an FR that depends on another waits for it through `Depends:` and then runs in its own session (development directive 33).
- Fan out from day one: each FR is its own cloud session. The project lead writes the fan-out manifest at kickoff and at every split, one FR per entry, `fanout manifest validate` green, to `/mnt/project-files/fanout/<repo>.json`, marks its own entry `lead` and keeps working it; the coordinator starts the rest. It never starts or messages other sessions itself (development directive 41, skill `fanout`).
- A job that drives Chrome on the Mac, the Pixel or the Mac's screen holds its device lease for the whole run (`lease run <device> --holder <name> --purpose <what> -- <command>`); plain compute is never queued (development directive 42).
- Mac work is pulled, never messaged: from a cloud session, `macjob enqueue` commits the job to your own branch and `macjob wait <id>` reads the answer; the Mac worker runs only commands this repo's `macjobs.toml` names on main (development directive 43, skill `fanout`).
- One FR per branch: a branch builds one FR, never a stack of FRs, and lands on its own after its own clean room as soon as it is built; a new FR carries no `Group:` line. A session holding more than one FR splits them, one branch per FR from main, and reports one line per FR, `SPLIT <FR>: <branch>` (development directive 44).
- The persistent coordinator owns the loop and the registry: it sweeps every project hourly, restarts or splits stalled sessions and lands finished work. A session registers its FR when it starts and reports it when it ends, and never holds the only record of an FR; `PRODUCT.md` stays the source of truth for FR status (development directive 45).

## Checked rules

What each check enforces is in its failure message.

- Gate: `git push` runs `scripts/gate.py --pre-push` (lefthook → `scripts/pre-push` → `scripts/gate`), over what the push touches; `--full` runs everything. There is no CI: `ci.yml` and zizmor are kept disabled (`tests/conformance/test_no_ci.py`).
- `main` moves only through the shared `land <branch...>`: `scripts/pre-push` refuses a push to `main` from anywhere but land's scratch tree (`goals/land.md`). `scripts/hooks/guard.py` denies skipping hooks, force pushes and backup copies (rules in `enforcement.toml`).
- Tree rules (`scripts/check.py`, tests in `tests/conformance/test_tree_rules.py`): Python only; `src/python/` holds code only; one config home (`pyproject.toml`, `lefthook.toml`); config is TOML; data is pointed to, never bundled (`repo.max_file_bytes` in `budgets.toml`); no backup copies; `CLAUDE.md` is the one line `@AGENTS.md`, an import, so the auto-mode reviewer reads these rules; a derived project has no `<Placeholder>` left; no comments in TOML.
- Same-change rules (`scripts/check.py --diff`, run by the gate on the pushed range): `src/` changes carry `PRODUCT.md` or `HISTORY.md`; new `scripts/` and `rules/` files carry `HISTORY.md`; a docs- or test-only change never bumps the version.
- Code rules: ruff and pyright strict (`pyproject.toml`), including the security rules, `print`, and `argparse` (CLIs use Typer); ast-grep bans comments in Python, Bash and YAML (`rules/`). Every rule has a canary in `tests/conformance/test_canaries.py`.
- Every tool runs as `uv run --locked <tool>` (`tests/conformance/test_locked_uv.py`); gitleaks runs as `.venv/bin/gitleaks`. semgrep is for governance, policy and taste: a rule moves prose → semgrep → ast-grep or ruff. `tools/semgrep.yml` holds the identity rules (development directive 15): no personal email address or home path in any changed file or pushed commit's author, committer or message, documents included, checked at each commit (`commit-msg`) and each push (`tests/conformance/test_owner_identity.py`). The owner's own name, address and private project names live in `~/.config/semgrep/owner.yml`, outside every repo; the gate adds it when present and prints `skipped: owner rules` when not.
- One FR per branch: `frgroup` (development's tool, a gate step on every push, documents included) fails a pushed branch whose commit subjects, changed paths, `PRODUCT.md` sections or `FR-group:` trailers reach more than one FR (an FR with no `Group:` line is its own group), or that changes code naming no group (`FR-group: none (<why>)` for work outside every FR); `land` ejects such a branch. Branches open before the rollout are listed in `[tool.frgroup] exempt`; the list only shrinks.
- Feature requests: one format (development directive 46). A new FR is `PRODUCT/FR-<n>/`: `FR_<n>_FEATURE.html` copied from `docs/FR_TEMPLATE.html`, `FR_<n>_EVAL.py` (Inspect AI) and `FR_<n>_CR.md`, every file prefixed `FR_<n>_`; status OPEN, IN PROGRESS or RESOLVED; a RESOLVED FR links its PR; `PRODUCT/PROJECT.md` numbers the owner inputs and `PRODUCT/README.md` is the index `frlint` writes. FRs already in `PRODUCT.md` keep their list form (`Status:` `open` or `done`, `PR:`, `Eval:`, `Live eval:`, `Substrate:`, `Owner inputs:`) and are not migrated; a `done` one is named by a test or eval (`tests/conformance/test_fr_coverage.py`). `frlint --check` (development's tool, a gate step) reads both and fails an FR missing a field, naming an eval that does not exist, or a stale index; a gap that predates the contract is listed in `[tool.frlint] known` until fixed. Clean rooms stop at 3 rounds per FR and report one line per FR (development directive 39).
- Traces (`src/python/traces/`, PRODUCT.md FR-7, development directive 38): every command runs through `traces.run` and reads, calls and reads the clock only through its recorder (`rec.read`, `rec.call`, `rec.now`); register it in `[tool.traces.commands]`. Raise an FR's `**Version:**` when its behaviour changes on purpose. `uv run --locked python src/python/traces replay [dir]` shadow-runs a random sample of 2 traces (`--sample N`, `--all` for every one); `mine --adapter module:function` turns runs from before into cases. Guide: `docs/traces.md`.
- Evals (`evals/run.py`): a regression, a failure, or a newly passing case missing from `evals/baseline.json` fails the gate.
- Tests: each run gets its own `work/test-tmp/<run>` as `TMPDIR` (`tests/conftest.py`); servers bind port 0 or `free_port()` (`tests/conformance/test_ports.py`).
- Budgets live in `budgets.toml`, each read by a check (`tests/conformance/test_budgets.py`).
- Claude Code hooks (`.claude/settings.json`, `scripts/hooks/`) run from the git root of the session's cwd, else `CLAUDE_PROJECT_DIR`; a hook that finds its script in neither says where it looked, and the guard then denies the call. `guard.py` before each tool call, `after_edit.py` after each edit, at each stop the land nudge (plain shell and git only, `goals/land.md`) and `stop_gate.py` (the `work/goal` checker); `dev_tools.py` runs `autonomy hook stop` and `autonomy hook ask` when `autonomy` is installed, installs `autonomy` and `land` at SessionStart only with `TEMPLATE_DEV_TOOLS=1`, and otherwise prints a skip line (development directive 26: only a line with autonomy's owner marker reaches the owner).
- Permissions (`.claude/settings.json`, `scripts/permits.py`, `tests/conformance/test_permissions.py`): routine steps (sync, test, gate, branch, push, land, PRs, reading runs) are allowed by narrow rules; secrets, uploads, force pushes, public repos and history rewrites are denied; new dependencies and settings edits ask. No allow rule may grant arbitrary code (`Bash(uv *)`, `Bash(git *)`, `Bash(*)`). Every case in `tests/conformance/permissions.toml` replays to its expected verdict in manual and auto mode; add a case with every new rule.

## Workflow

```sh
uv run --locked python scripts/worktree.py <name>      # branch work/<name> + worktree ../<repo>-worktrees/<name>
uv sync && uv run --locked python scripts/setup.py     # in the new worktree; SessionStart also runs it
uv run --locked python scripts/gate.py --full          # everything; without --full, only what the diff touches
git push -u origin HEAD                                # the pre-push gate runs; a green push is ready to land
land work/a work/b                                     # gate the stacked branches, fast-forward main (optional toolchain)
uv run --locked python scripts/goal.py new <name> --outcome '<command>'   # a frozen goal checker (directive 01)
uv run --locked python scripts/release.py --bump patch|minor [--dry-run]  # from the trunk; lands release/vX.Y.Z through land, then tags (directive 14)
```

- Every workstream runs in its own session, branch and worktree (development directive 16).
- `devtools/` is the shared toolchain (land, mirror, frlint, frgroup, preflight and the rest), template-py's alone: a derived project never copies it, and its own gate is `devtools/gate.py` (`devtools/README.md`).
- A goal checker holds the session to its outcomes and the definition of done; `echo <dir> > work/goal` makes the Stop hook run it too.
- `goals/` holds outcomes as tests: `<name>.md` states the outcome and its `/goal` line, `test_<name>.py` checks it against real state and names the next action. Claude runs the actions; hooks only point at the test. First: `goals/land.md`.
- Go tools fail TLS checks in the macOS sandbox (`x509 OSStatus -26276`), so none run locally; `gh` runs outside the sandbox.
