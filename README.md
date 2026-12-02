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

This repo is a GitHub template repository. It carries the reusable structure of a Python project — product file, history, agent brief, CI, source layout, tests and evals — with all product content replaced by placeholders. The toolchain is the Harness Python set: uv, ruff, pyright (strict), ast-grep, pytest, semgrep, gitleaks, trivy and zizmor, configured from one `pyproject.toml` and one `lefthook.toml`.

1. On GitHub, click **Use this template → Create a new repository** (or `gh repo create <owner>/<name> --template djdk-inc/template-py`).
2. Clone it, then run `uv sync` and `uv tool install lefthook && lefthook install`.
3. Replace every `<placeholder>`: the project name and one-liner above, the name and description in `pyproject.toml`, the copyright holder in `LICENSE`, and the starter sections of `PRODUCT.md`, `HISTORY.md`, and `AGENTS.md`.
4. Write the first real code in `src/python/` (add `src/ts/` or another language folder only when the project actually gains that language), and the first end-to-end test in `tests/e2e/`.
5. Run the gate in `AGENTS.md` — it must pass before the first commit counts.
6. Commit and push; verify the landing by reading the remote HEAD back and confirming it equals your local commit.
7. From then on, product work flows through `PRODUCT.md`: the owner publishes feature requests there, an agent picks one up by number and builds it end to end.

For TypeScript / Bun / web projects, use [djdk-inc/template-ts](https://github.com/djdk-inc/template-ts) instead.
