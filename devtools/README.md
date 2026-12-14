# devtools

The shared toolchain every djdk-inc repo runs: `land`, `autonomy`, `paved`, `policy`, `fanout`, `preflight`, `mirror`, `frlint`, `frgroup`, `lease` and `macjob`. It moved here from djdk-inc/development on 2026-12-14, so development holds only prose (its AGENTS.md and directives) and all Python tooling lives in template-py.

- **Install:** the cloud setup script, `devtools/preflight/setup.sh`, installs the tools from the template-py commit that `devtools/preflight.toml` `[devtools]` pins. Paste the whole file into a cloud environment's setup script. Elsewhere: `uv tool install "git+https://github.com/djdk-inc/template-py@<commit>#subdirectory=devtools"` with a full commit sha.
- **Gate:** `uv run --locked python gate.py` from this folder runs lock, ruff, format, pyright, pytest, paved, policy, frlint and the directive registry; mirror and pins run from template-py's root, where Dependabot is configured, (`python -m enforcement` against the development checkout beside template-py). template-py's own gate runs it whenever a push touches `devtools/`.
- **Sessions:** start a session in this folder to work on the tools; `.claude/settings.json` here wires preflight, autonomy and fanout.
- **Derived projects** never copy this folder: template-py's tree check fails a derived project that holds `devtools/`.
- **FRs:** the toolchain's FRs are in `PRODUCT.md` and `PRODUCT/` here.
