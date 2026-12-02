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

## <Area or decision>

`<path/to/file>`, `<path/to/other-file>`

- <The decision, and the reason for it.>
- <What the alternative was, and what it cost or broke.>

## Zero-prompt environment

`.claude/settings.json`, `scripts/setup.py`, `scripts/audit.py`, `tools/binaries.toml`, `lefthook.toml`, `.github/workflows/ci.yml`

- The goal is that an agent session finishes requested work with no permission prompts. Every fix below comes from running the gate inside Claude Code's macOS sandbox (2026-12-02) and recording what failed.
- `uv tool install lefthook` writes `~/.local/share/uv`, which the sandbox can't write. lefthook is now a dev dependency, so `uv sync` puts it in `.venv/bin`.
- gitleaks and trivy were "put on PATH" by hand, so a fresh session failed its first commit. `scripts/setup.py` now downloads gitleaks from its GitHub release with `curl`, checks the published sha256, and installs it into `.venv/bin`. The versions live in `tools/binaries.toml`. `curl` uses file-based CA certificates, so it works in the sandbox.
- trivy is gone. On macOS it verifies TLS through the system keychain, which the sandbox blocks (`x509: OSStatus -26276`), and it reads `~/.docker/config.json` credential helpers, which fail too. pip-audit does the same job for a uv project, runs in Python, and works in the sandbox. It audits only runtime dependencies (`uv export --no-dev`): the dev tools carry their own transitive CVEs (semgrep's opentelemetry pins, for example), which don't ship.
- semgrep writes `~/.semgrep` on every run. `SEMGREP_SETTINGS_FILE`, `SEMGREP_LOG_FILE` and `SEMGREP_VERSION_CACHE_PATH` point it at `work/semgrep/`, set in `.claude/settings.json` and in the lefthook job.
- `gh` is listed in `sandbox.excludedCommands`. It fails the same keychain TLS check inside the sandbox, and its allow rules keep it prompt-free outside.
- CI never passed before this change: `aquasecurity/trivy-action@0.28.0` doesn't exist (the tag is `v0.28.0`). `gitleaks/gitleaks-action` also needs a paid license key on organization accounts. CI now runs the same `scripts/setup.py` and binaries as local hooks. Actions are pinned to commit SHAs, the token is read-only, and checkout doesn't persist credentials, so zizmor reports no findings.
- Pushing workflow files with a `gh` OAuth token needs the `workflow` scope; the template's first push lacked it. README lists `gh auth refresh -s workflow` as a one-time host step. Pushing through a git credential that already has the scope works as is.
- The pre-push gates for lockfile and workflow changes used `git diff @{push}`. On a branch's first push `@{push}` doesn't resolve, the diff prints nothing, and the gate passed without running. They now use lefthook's `glob` on its own push-file list.
