<h1 align="center"><Project name></h1>

<p align="center"><One line: what this project does, for whom.></p>

## Install

<How a user installs this project. One command or one download, then the one-time setup steps, numbered. State the platforms it supports.>

## What it does

- **<Feature 1>**: <one line>
- **<Feature 2>**: <one line>
- **<Feature 3>**: <one line>

## More

- [PRODUCT.md](PRODUCT.md): every feature, default and rule — and the feature-request queue.
- [AGENTS.md](AGENTS.md): building, testing and releasing.
- [HISTORY.md](HISTORY.md): why the code is the way it is.
- License: MIT — see [LICENSE](LICENSE).

---

## Starting a project from this template

This repo is a GitHub template repository. It carries the reusable structure of a Python project — product file, history, agent brief, pre-push gate, source layout, tests and evals — with all product content replaced by placeholders. The toolchain is: uv, ruff, pyright (strict), ast-grep, pytest, gitleaks, pip-audit, semgrep and zizmor, configured from one `pyproject.toml` and one `lefthook.toml`. There is no CI: the git pre-push hook is the merge gate.

- semgrep is for governance, policy and taste: a project's own rules, kept in `tools/semgrep.yml`. A rule usually moves prose → semgrep → ast-grep or ruff, as far down that chain as it can go. It ships with two identity rules, a personal email address and a home directory path, which the gate runs on every push, documents and commit authors included. To catch your own name, address or private project names, put your own rules in `~/.config/semgrep/owner.yml`: they never enter a repo, so they cannot leak what they list. The template's security rules already live in ruff (`S102`, `S301`, `S307`, `S602`).
- zizmor audits `.github/workflows/`. `ci.yml` is kept as a framework but disabled (`if: false` on its job, manual trigger only), so neither it nor zizmor runs.

1. On GitHub, click **Use this template → Create a new repository** (or `gh repo create <owner>/<name> --template djdk-inc/template-py`).
2. Clone it, then run `uv sync && uv run --frozen python scripts/setup.py`. That installs every tool into `.venv/bin` and the git hooks, the pre-push gate among them.
   One-time host steps, before the first agent session, so no session stops to ask:
   - If git pushes with a `gh` OAuth token, run `gh auth refresh -h github.com -s workflow`. Without that scope GitHub refuses any push that changes `.github/workflows/`, which is why this template's first workflow commit had to be pushed separately.
   - Merge your own sandbox defaults into `~/.claude/settings.json` once (network hosts, `gh *` excluded). The repo's `.claude/settings.json` covers the rest.
3. Replace every `<placeholder>`: the project name and one-liner above, the name and description in `pyproject.toml`, the copyright holder in `LICENSE`, and the starter sections of `PRODUCT.md`, `HISTORY.md`, and `AGENTS.md`.
4. Write the first real code in `src/python/` (add `src/ts/` or another language folder only when the project actually gains that language), and the first end-to-end test in `tests/e2e/`.
5. Commit on a branch and `git push`: the pre-push hook runs the gate (`scripts/gate.py`, see `AGENTS.md`). Never skip it; a pushed, green branch is ready to land.
6. Land it on `main`. The owner lands with `land <branch...>` from [djdk-inc/development](https://github.com/djdk-inc/development), the owner's private toolchain and optional: without it, merge the pushed, green branch yourself. Nothing waits on CI; there is none.
   - The Claude Code hooks call `autonomy` and `land` from that toolchain only when they are installed, and print a `dev tools skipped:` line otherwise. `TEMPLATE_DEV_TOOLS=1` makes the SessionStart hook install them, pinned to one commit, for anyone with access.
7. From then on, product work flows through `PRODUCT.md`: the owner publishes feature requests there, an agent picks one up by number and builds it end to end.

For TypeScript / Bun / web projects, use [djdk-inc/template-ts](https://github.com/djdk-inc/template-ts) instead.
