# Weekly autonomy run

The brief for the scheduled weekly run (directive 26). It runs on the Mac,
because the transcripts it mines live only in `~/.claude/projects` there.

## Done when

- `autonomy extract` has run, and `autonomy digest --since <last digest date>`
  has written this week's digest to `~/workspace/autonomy-data/digests/`.
  The first run uses `--since 2026-01-01`.
- Every interrupt that recurs (twice or more, or once with a plainly
  general rule) has one landed remedy. The remedies, most preferred first:
  1. Code in both templates, the same change in each: a guard rule, a
     settings allow rule or sandbox setting, a hook, or a script.
     Permission prompts and blocked calls that recur three or more times
     land here.
  2. An entry in `autonomy/decisions.toml` with `when`, `answer` and
     `evidence` (event ids from `events.jsonl`).
  3. A directive rewrite in `directives/`.
- Every held question that David's reply corrected (the digest's "Hook
  replay" list) is resolved: the rule that settled it is narrowed or
  retired, or the agent's misread is recorded as its own decision.
- Prose that invites asking is gone. Lines in `directives/` and in the
  templates' `AGENTS.md` such as "confirm with David", "ask before" or
  "check with the user" either state the default or name one of the five
  NEEDS DAVID categories.
- Changes land through each repo's own path, every repo in its own
  worktree:
  - development (`~/workspace/Development-worktrees/`)
  - template-py (`uv run python scripts/worktree.py <name>`)
  - template-ts (`bun scripts/worktree.ts <name>`)

  Each push runs the gate; `land <branch>` moves main.
- After development lands, `uv tool install --force
  git+https://github.com/djdk-inc/development` refreshes the installed
  `autonomy` and `land`, so every session's hooks read the new ledger.
- The run's report is in `~/workspace/autonomy-data/reports/<date>.md`. It
  gives the replay share before and after, each remedy with its commit,
  and every interrupt left unsettled with the reason.

## Never

- Settle a question in one of the five NEEDS DAVID categories (directive
  26).
- Widen an allow rule to cover `rm -rf` outside the repo, force pushes,
  `--no-verify`, a push to main, or any deny rule in the templates' guards.
- Copy transcript text into a repo beyond the short question an entry
  matches. Events stay in the data home (directive 15).
