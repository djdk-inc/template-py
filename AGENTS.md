# Project instructions

This file is the agent brief for this repo. It holds the actual rules.
`CLAUDE.md` is a one-line shim pointing here; never put real content in it.

## What this project is

<One paragraph: what the project does, who it is for, and where it runs.
The product truth lives in `PRODUCT.md`; the reasons behind the code live
in `HISTORY.md`.>

## Rules

- Read `PRODUCT.md` and `HISTORY.md` before changing behavior.
- Python only, target 3.12 in this template (the Harness pin; the general target is 3.14 — see development directive 05). Fully typed; pyright runs in strict mode. CLIs use Typer.
- Toolchain, one tool per job, no duplicates: uv (env and packages), ruff (lint and format), pyright (types), ast-grep (structural rules in `rules/`, config in `sgconfig.yml`), pytest with pytest-xdist (tests), semgrep (one vendored file, `tools/semgrep.yml`), gitleaks (secrets), pip-audit (runtime dependency CVEs, `scripts/audit.py`), zizmor (workflow security), lefthook (hooks, `lefthook.toml`). Every tool lives in `.venv/bin`; nothing is installed globally. Non-Python binaries are pinned with checksums in `tools/binaries.toml`.
- One config home: `pyproject.toml` holds ruff, pyright and pytest config. One hook file: `lefthook.toml`. Dependencies are locked in `uv.lock`; never edit it by hand.
- Code lives in `src/`, split by language: `src/python/`, `src/ts/`, and so on. `src/` holds code only — config, data, and tests live in their own top-level folders.
- No comments and no docstrings in code (enforced by the ast-grep rule in `rules/no-comments.yml`, with a marked `# exception: <reason>` as the only way out). Names and structure carry the meaning. Reasons go in `HISTORY.md`.
- Data is pointed to, never bundled. Data lives in its own home outside this repo; code references it by pointer (a path or location file). Only code ships in this repo. A default config may ship; the user's own config lives outside the repo and overrides the default.
- Human-edited config is TOML; machine data tables are JSONL; single structured documents stay JSON.
- A change that changes user-visible behavior updates `PRODUCT.md` in the same change.
- Feature requests live in the Feature requests section of `PRODUCT.md`. Pick one up by its number, build it end to end, and mark it done there.
- Version: the version lives only in `pyproject.toml` (`[project] version`). It moves only at release, through `scripts/release.py` (development directive 14): `--bump minor` (`y`) when the release carries a feature, `--bump patch` (`z`) when it is only fixes. An agent never bumps `x` or names a release; the release script refuses it. Docs- or test-only changes do not bump it.
- Backup is a git commit only, and it counts only when the landing is verified: push, then read the remote HEAD back and confirm it equals the local commit. Never create `.bak` files, `backups/` folders, or archive copies in the working tree.

## Parallel workstreams

Parallel work is the default (development directive 16). Every workstream — a feature, a bug, a fix — runs in its own session, on its own branch, in its own worktree. Two workstreams sharing a tree is a defect, and so is a test run in another workstream's tree or in shared scratch.

```sh
uv run python scripts/worktree.py <name>   # branch work/<name> + worktree ../<repo>-worktrees/<name>, from main
# work and commit inside the worktree; run uv sync && uv run python scripts/setup.py there first
uv run python scripts/land.py              # from the worktree: land the branch on main
uv run python scripts/land.py --register <file>   # also insert the workstream's register row into PRODUCT.md
uv run python scripts/land.py --remove            # also remove the worktree and branch after landing
uv run python scripts/land.py --batch work/a work/b   # from the main worktree: stack ready branches, one gate, one push
```

- Landing goes through `scripts/land.py` only: it holds a lock in the shared git dir, rebases the branch (or, with `--batch`, stacks every listed branch) onto current `main`, fast-forwards `main`, runs the gate once on the merged result with the landing's own diff, and pushes only on green, verified by reading the remote HEAD back. A red or conflicting batch leaves `main` where it was and names the branch to bisect. A gate failure resets `main` to where it was. A rebase conflict goes back to the owning workstream — never resolve it by taking another workstream's files.
- FR numbers and version bumps are allocated at landing, never claimed mid-flight. The workstream carries its register row in a file with `FR-NNN` where the number goes; the landing step assigns the next number and inserts the row under `### Queue` in `PRODUCT.md`.
- The `.claude/settings.json` deny on direct pushes to `main` stays: the landing helper is the sanctioned path to `main`, run deliberately.

## Environment

A Claude Code session here runs with no permission prompts. That holds when:

- `.claude/settings.json` is committed: toolchain hosts allowed, local port binding on, `gh` run outside the sandbox, pushes to `main` denied.
- The SessionStart hook has run `uv sync` and `scripts/setup.py`, so every tool is in `.venv/bin` and the git hooks are installed.
- Every tool works inside the sandbox. Tools that would write to the home folder keep their state in `work/` (semgrep). Go tools that fetch over TLS on macOS fail certificate checks in the sandbox (`x509 OSStatus -26276`), so they are not used locally; `gh` is the exception and runs outside the sandbox.
- The one-time host steps in README are done.

## Testing

`scripts/gate.py` is the gate. Done means it passes.

```sh
uv sync
uv run python scripts/setup.py
uv run python scripts/gate.py --full      # everything, every independent step at once
uv run python scripts/gate.py             # only what the diff vs origin/main touches (--base REF, --dry-run)
uv run python scripts/audit.py            # runtime dependency CVEs (also in CI and pre-push on lockfile change)
```

The gate is fast by construction (development directive 23):

- Steps run concurrently: check, lint, pyright, ast-grep, the conformance suite, the tests and the evals. Test files run across one xdist worker per core (`--dist loadfile`), slowest first from `work/test-timings.json`; files named `perf` or `budget` run alone after, because they measure the machine.
- Test servers bind port 0 or take `free_port()` (`tests/support/ports.py`); a fixed port or a random window fails `tests/conformance/test_ports.py`.
- The gate runs what the diff touches: documents only run nothing; a changed test file runs that file; `evals/` runs the evals; anything else, including any path no rule names, runs everything (fails closed, directive 19). Every run prints `selection: none | partial | full`.
- A full run over `gate.full_seconds` in `budgets.toml` is red, named, never averaged away (directives 13, 20).

## Enforcement

The directives in [djdk-inc/development](https://github.com/djdk-inc/development) are enforced by code wherever code can check them. `enforcement.toml` is the one map from each directive to the hook, rule, script or test that enforces it, or to the reason it is still prose. `tests/conformance/test_enforcement.py` fails the gate when a directive has no entry, a mechanism path is missing, or a prose-only entry gives no reason.

- Claude Code hooks (`.claude/settings.json`, code in `scripts/hooks/`):
  - PreToolUse `guard.py`: denies skipping the git hooks (`--no-verify`, `LEFTHOOK=0`, `core.hooksPath`), pushing or force-pushing `main` outside `scripts/land.py`, edits on the `main` branch, and edits to a frozen goal checker. Its Bash rules live in `enforcement.toml` under `[[guard.bash]]`. If it cannot read its rules it denies (fails closed).
  - PostToolUse `after_edit.py`: ruff-fixes and formats each edited Python file and runs ast-grep on it; what is left comes back to the session at once.
  - Stop `stop_gate.py`: a turn cannot end with the gate red on the tree's diff, or with the goal named in `work/goal` red or tampered. It holds one round; a second stop is let through so a blocked session can say what it lacks.
- Goals (development directive 01): `uv run python scripts/goal.py new <name> --outcome '<command>'...` writes a self-contained checker from `goals/check.template.py` to `~/workspace/goal-checks/<name>-<time>/`, records its sha256, and runs it to prove it red first. Besides the stated outcomes it checks the definition of done: tree clean, everything pushed, the work branch landed and deleted, and the full gate green on a fresh clone of `main`. Hold the session to it with `/goal`, and `echo <dir> > work/goal` so the Stop hook runs it too.
- Conformance suite (`tests/conformance/`): the enforcement map, the hooks' decisions, gate selection, every ast-grep rule rejecting a canary, every shipped FR named by a test or eval, every budget read by a check, one home for the version, budgets and directive map, OS-assigned ports, and a release refusing an `x` bump.

- End-to-end tests that mirror actual user behavior are the tests kept long-term. Unit tests cover non-obvious pure logic only; delete tests that restate config, constants, or library behavior.
- Evals (`evals/`) drive the built project as a user would. Expected values describe correct behavior, so known gaps stay visible in `evals/baseline.json`. A case that regresses fails CI; when a case starts passing, update the baseline in the same change.
- Every user-reported bug becomes a test or eval case that fails before the fix.
- Test runs never share scratch: `tests/conftest.py` gives every run its own `work/test-tmp/<run>` directory as `TMPDIR` (and as pytest's temp root), removed when the session ends. Tests stage files under `TMPDIR`, never the shared system temp.
- Hostile fixtures for rendered surfaces live in the optional `tests/rendering/` module (marker `rendering`, exercised by `tests/rendering/test_hostile_media.py`): a media server that errors twice then serves, errors forever, lists a file that is absent, serves a zero-byte file, and serves extreme-length text. It runs out of the box; delete the folder and the marker if the project has no rendered surface.

## Releases

Releases are cut locally, in one command. CI never publishes; it only mirrors the gate.

```sh
uv run python scripts/release.py --bump patch   # fixes only
uv run python scripts/release.py --bump minor   # the release carries a feature
uv run python scripts/release.py --dry-run      # print the plan, change nothing
```

- `scripts/release.py` refuses a dirty tree, a non-`main` branch, or a HEAD that differs from `origin/main`. It bumps the version in `pyproject.toml` (development directive 14: `y` for a feature, `z` for fixes; an agent never bumps `x` or names a release), builds, runs the gate, zips `dist/` into `release/`, commits the bump, tags `v<x.y.z>`, pushes, and publishes the GitHub Release with `gh release create` (`--notes <file>` for notes, generated notes otherwise). The push is verified by reading the remote HEAD back, and the release by reading it back.
- `.github/workflows/ci.yml` is an optional mirror, off by default (manual runs only: `gh workflow run ci`): it re-runs the same commands as the local hooks. Deleting it changes nothing about how releases ship.
- Never replace a published release artifact.
