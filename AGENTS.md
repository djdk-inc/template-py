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

- Before an FR's cleanup deletes anything, run `uv run --frozen python scripts/fr_run.py cleanup`; it prints the `FR-RUN` lines (PRODUCT tree, intermediates) that the FR30 eval reads from the session transcript. `scripts/setup.py` prints the `FR-RUN start` line on a `work/fr-` branch.

## A run's decisions and setup

- `run-policy.toml` pre-answers a run's decisions: land on green without asking, the eight answers below, and what is denied. `just contract FR<n>` refuses a policy that lacks any of them and prints every answer into the run's contract. Follow them; never ask what they answer.
  1. **Keep going:** always continue to the next step until the FR's own eval passes, then `land --auto`.
  2. **Scope and order:** follow the FR's own order and drop anything outside its outcome. Scope is soft: no check refuses a merge for it.
  3. **Cleanup:** always clean up what your own work made (branches, worktrees, temp files); leave alone what another live workstream owns.
  4. **Security fix:** `remedy` does it, in `land` and in the gate: it upgrades to the fixed stable version, overriding a parent's pin; with no fix it removes the package or the tool that pulls it in, records it in `security-escalations.toml` for DK, and stays red while anything still uses it. No advisory is accepted.
  5. **Settings and toolchain:** take the shared baseline from template-py (`baseline sync`).
  6. **Scheduled work:** launchd on the Mac, written by `landq/launchd.py`. No Cloud Run.
  7. **FR bookkeeping:** update FR status, PR links and the PRODUCT index (`frlint` writes it) without asking, straight to main through `land`.
  8. **Design talk:** no pre-set answer; the FR is workshopped with DK before setup starts.
  Package approval is a check result, never a question.
- Before an FR's run, `just contract FR<n>` (no model call) prints the run's `/goal` line only when everything the run needs is there; `just eval FR<n>` is what that goal waits for. An FR folder holds `FR_<n>_CONTRACT.toml` and `FR_<n>_SETUP_EVAL.py` beside its outcome eval (`devtools/README.md` → frsetup, the shared toolchain's).

## Checked rules

What each check enforces is in its failure message.

- Gate: `git push` runs `scripts/gate.py --pre-push` (lefthook → `scripts/pre-push` → `scripts/gate`), over what the push touches; `--full` runs everything. There is no CI: `ci.yml` and zizmor are kept disabled (`tests/conformance/test_no_ci.py`).
- `main` moves only through the shared `land <branch...>`: `scripts/pre-push` refuses a push to `main` from anywhere but land's scratch tree (`goals/land.md`).
- Tree rules (`scripts/check.py`, tests in `tests/conformance/test_tree_rules.py`): Python only; `src/python/` holds code only; one config home (`pyproject.toml`, `lefthook.toml`); config is TOML; data is pointed to, never bundled (`repo.max_file_bytes` in `budgets.toml`); no backup copies; `CLAUDE.md` is the one line `@AGENTS.md`, an import, so the auto-mode reviewer reads these rules; a derived project has no `<Placeholder>` left; no comments in TOML.
- Same-change rules (`scripts/check.py --diff`, run by the gate on the pushed range): `src/` changes carry `PRODUCT.md` or `HISTORY.md`; new `scripts/` and `rules/` files carry `HISTORY.md`; a docs- or test-only change never bumps the version.
- Code rules: ruff and pyright strict (`pyproject.toml`), including the security rules, `print`, and `argparse` (CLIs use Typer); ast-grep bans comments in Python, Bash and YAML (`rules/`). Every rule has a canary in `tests/conformance/test_canaries.py`.
- Every tool runs as `uv run --locked <tool>` (`tests/conformance/test_locked_uv.py`); gitleaks runs as `.venv/bin/gitleaks`.
- Feature requests: one format (development directive 46). A new FR is `PRODUCT/FR-<n>/`: `FR_<n>_FEATURE.html` copied from `docs/FR_TEMPLATE.html`, `FR_<n>_EVAL.py` (Inspect AI) and `FR_<n>_CR.md`, every file prefixed `FR_<n>_`; status OPEN, IN PROGRESS or RESOLVED; a RESOLVED FR links its PR; `PRODUCT/PROJECT.md` numbers the owner inputs and `PRODUCT/README.md` is the index `frlint` writes. FRs already in `PRODUCT.md` keep their list form (`Status:` `open` or `done`, `PR:`, `Eval:`, `Live eval:`, `Substrate:`, `Owner inputs:`) and are not migrated; a `done` one is named by a test or eval (`tests/conformance/test_fr_coverage.py`).
- Traces (`src/python/traces/`, PRODUCT.md FR-7, development directive 38): every command runs through `traces.run` and reads, calls and reads the clock only through its recorder (`rec.read`, `rec.call`, `rec.now`); register it in `[tool.traces.commands]`. Raise an FR's `**Version:**` when its behaviour changes on purpose. `uv run --locked python src/python/traces replay [dir]` shadow-runs a random sample of 2 traces (`--sample N`, `--all` for every one); `mine --adapter module:function` turns runs from before into cases. Guide: `docs/traces.md`.
- Evals (`evals/run.py`): a regression, a failure, or a newly passing case missing from `evals/baseline.json` fails the gate.
- Tests: each run gets its own `work/test-tmp/<run>` as `TMPDIR` (`tests/conftest.py`); servers bind port 0 or `free_port()` (`tests/conformance/test_ports.py`).
- Budgets live in `budgets.toml`, each read by a check (`tests/conformance/test_budgets.py`).
- No Claude Code hooks: `.claude/settings.json` holds permissions, sandbox and env only (the owner removed every hook on 2026-12-13).
- Permissions (`.claude/settings.json`, `scripts/permits.py`, `tests/conformance/test_permissions.py`): `allow` is plain `Bash`, `Edit` and `Write`; the repo file denies nothing, so a disposable cloud session is never stopped. On the Mac, secrets, uploads, force pushes, public repos and history rewrites are denied by `docs/mac-settings.json`, merged into `~/.claude/settings.json` by the owner. Every deny and ask case in `tests/conformance/permissions.toml` replays to its expected verdict; add a case with every new deny or ask rule.

## Workflow

```sh
uv run --locked python scripts/worktree.py <name>      # branch work/<name> + worktree ../<repo>-worktrees/<name>
uv sync && uv run --locked python scripts/setup.py     # in the new worktree; SessionStart also runs it
just build | just test | just release [--bump patch|minor]   # the front door (directive 49): each recipe is one call into uv; `just --list`
uv run --locked python scripts/gate.py --full          # everything; without --full, only what the diff touches
git push -u origin HEAD                                # the pre-push gate runs; a green push is ready to land
land work/a work/b                                     # gate the stacked branches, fast-forward main (optional toolchain)
uv run --locked python scripts/goal.py new <name> --outcome '<command>'   # a frozen goal checker (directive 01)
uv run --locked python scripts/release.py --bump patch|minor [--dry-run]  # from the trunk; lands release/vX.Y.Z through land, then tags (directive 14)
```

- Every workstream runs in its own session, branch and worktree (development directive 16).
- `devtools/` is the shared toolchain (land, preflight and the rest), template-py's alone: a derived project never copies it, and its own gate is `devtools/gate.py` (`devtools/README.md`).
- A goal checker holds the session to its outcomes and the definition of done; `echo <dir> > work/goal` makes the Stop hook run it too.
- `goals/` holds outcomes as tests: `<name>.md` states the outcome and its `/goal` line, `test_<name>.py` checks it against real state and names the next action. Claude runs the actions; hooks only point at the test. First: `goals/land.md`.
- Go tools fail TLS checks in the macOS sandbox (`x509 OSStatus -26276`), so none run locally; `gh` runs outside the sandbox.
