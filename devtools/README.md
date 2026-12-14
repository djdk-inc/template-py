# devtools

The shared toolchain every djdk-inc repo runs: `land`, `autonomy`, `paved`, `policy`, `fanout`, `preflight`, `mirror`, `frlint`, `frgroup`, `lease` and `macjob`. It moved here from djdk-inc/development on 2026-12-14, so development holds only prose (its AGENTS.md and directives) and all Python tooling lives in template-py.

- **Install:** the cloud setup script, `devtools/setup.sh`, installs uv, git, gh and these tools only from the djdk-inc Artifact Registry (generic repo, us-west1), each file pinned by sha256; a fresh session downloads the latest `setup` from the registry with the Default environment's network secret. Mac: `scripts/hooks/dev_tools.py install` downloads the pinned wheels with your own gcloud account.
- **Gate:** `uv run --locked python gate.py` from this folder runs lock, ruff, format, pyright, pytest, paved, policy, frlint and the directive registry; mirror and pins run from template-py's root, where Dependabot is configured, (`python -m enforcement` against the development checkout beside template-py). template-py's own gate runs it whenever a push touches `devtools/`.
- **Sessions:** start a session in this folder to work on the tools; `.claude/settings.json` here wires preflight, autonomy and fanout.
- **Derived projects** never copy this folder: template-py's tree check fails a derived project that holds `devtools/`.
- **FRs:** the toolchain's FRs are in `PRODUCT.md` and `PRODUCT/` here.
