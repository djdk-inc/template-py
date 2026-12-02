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
- Version: the version lives only in `pyproject.toml` (`[project] version`). Bump it on every distributable build — patch fixes, minor features, major breaks. Docs- or test-only changes do not bump it.
- Backup is a git commit only, and it counts only when the landing is verified: push, then read the remote HEAD back and confirm it equals the local commit. Never create `.bak` files, `backups/` folders, or archive copies in the working tree.

## Environment

A Claude Code session here runs with no permission prompts. That holds when:

- `.claude/settings.json` is committed: toolchain hosts allowed, local port binding on, `gh` run outside the sandbox, pushes to `main` denied.
- The SessionStart hook has run `uv sync` and `scripts/setup.py`, so every tool is in `.venv/bin` and the git hooks are installed.
- Every tool works inside the sandbox. Tools that would write to the home folder keep their state in `work/` (semgrep). Go tools that fetch over TLS on macOS fail certificate checks in the sandbox (`x509 OSStatus -26276`), so they are not used locally; `gh` is the exception and runs outside the sandbox.
- The one-time host steps in README are done.

## Testing

The gate below is done. Done means it passes, in this order:

```sh
uv sync
uv run python scripts/setup.py
uv run python scripts/check.py
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run ast-grep scan
uv run pytest -x -q -n auto
uv run python evals/run.py
uv run python scripts/audit.py
```

- End-to-end tests that mirror actual user behavior are the tests kept long-term. Unit tests cover non-obvious pure logic only; delete tests that restate config, constants, or library behavior.
- Evals (`evals/`) drive the built project as a user would. Expected values describe correct behavior, so known gaps stay visible in `evals/baseline.json`. A case that regresses fails CI; when a case starts passing, update the baseline in the same change.
- Every user-reported bug becomes a test or eval case that fails before the fix.

## Releases

- Build (`uv run python scripts/build.py`), run the gate, and confirm the version bump before publishing.
- Publish from `main` only with a verified landing: the pushed commit's remote HEAD read back equal to local.
- Never replace a published release artifact.
