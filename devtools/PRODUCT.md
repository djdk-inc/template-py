# Development

David's rules for how every project is built, and the shared tools that hold them (`land`, `autonomy`, `paved`,
`policy`, `fanout`, `preflight`, `mirror`, `frlint`). `AGENTS.md` indexes the directives; this file holds the feature requests for the
tools, in the template-py format (directive 31).

## Security risks, ranked

From the read-only audit of 2026-12-13 across the 13 djdk-inc repos, the cloud Default environment, and the Mac
audit of 2026-12-12 ("Personal security planning"). Likelihood and impact are high, medium or low. FR-3 to FR-9
close the supply-chain rows; the rest are the roadmap below.

| # | Risk | Where | Likely | Impact | Fix |
|---|------|-------|--------|--------|-----|
| 1 | Any dependency version the public registries serve installs the moment a lock is refreshed: no approval, no health check, no internal source. A hijacked release reaches every repo within one `uv lock --upgrade`. | every `uv.lock` (12) and `bun.lock` (2); no `[[tool.uv.index]]`, no `exclude-newer` | high | high | FR-3 to FR-6 |
| 2 | Known-vulnerable versions are locked today: requests 2.31.0 (8 repos), mcp 1.29.0 (9), opentelemetry-api 1.37.0 (7), wcmatch 8.5.2 (9), zod 4.4.3 (stylist, high). Scans miss them: template-py's `scripts/audit.py` checks runtime deps only (`--no-dev`) and groceries, harvester, stylist and in-flight run no scan. | locks; `template-py/scripts/audit.py` | certain | medium | FR-3, FR-7 |
| 3 | Unlocked installs fetch whatever is newest and run it: `uv run --with pytest --with inspect-ai` (in-flight spec hook), `uvx --from git+ssh://...development` (harvester `build.sh`), `uv tool install git+https://...development` at every medbot SessionStart, `curl https://claude.ai/install.sh \| bash` and an unlocked `pip install -r` (stylist `cloud.py` image), `ghcr.io/astral-sh/uv:latest` (restaurants `Dockerfile`), `Bash(bunx *)` pre-allowed (in-flight). | repo code, hooks, images, settings | high | high | FR-8, FR-9 |
| 4 | An agent with a shell can reach any host: the cloud Default environment's network is unrestricted, and the Mac sandbox allows `*.googleapis.com`, `api.github.com` and huggingface, which accept uploads. Exfiltration needs one injected instruction. | Default environment; `~/.claude/settings.json` | medium | high | roadmap 1, after FR-6 |
| 5 | The Mac pre-allows an unsandboxed terminal (`mcp__terminal__run_in_terminal`, `open_terminal_tab`), and its guard hooks live in sandbox-writable `~/workspace/harness` and fail open when missing. | `~/.claude/settings.json` | medium | high | roadmap 2 |
| 6 | Connectors carry outbound and destructive tools (Gmail send, forward, trash; Drive share, trash; Chrome with password autofill) that a prompt injection in mail or a page can call as David. | connector settings | medium | high | roadmap 3 |
| 7 | Broad agent allows: `Bash(uv *)` and `Bash(git *)` in 8 repos allow any `uv run` code and any git config; `gh *` runs outside the sandbox with the GitHub token in 9 repos. | repo `.claude/settings.json` | medium | medium | roadmap 4 |
| 8 | Plugins and shared tools load from mutable sources: the in-flight marketplace auto-updates from git, the checkbox plugin loads from a writable folder, development tools install from the head of main. | `~/.claude/settings.json`, hooks | low | high | FR-9, roadmap 5 |
| 9 | GitHub Actions in harvester and stylist use tag refs (`actions/checkout@v4`, `setup-uv@v5`, `setup-bun@v2`) and harvester's workflow sets no `permissions:`; stylist's release job holds the signing key. All are `workflow_dispatch` only (directive 25), so exposure is low. | `.github/workflows` | low | medium | roadmap 6 |
| 10 | No committed secrets found (tokens, keys, `.env`, `.p12`, service-account JSON) in any tracked file. Secrets sit in GCP Secret Manager and environment network secrets. | all repos | n/a | n/a | keep: roadmap 7 adds a gate scan |

## Security roadmap (after the mirror)

Ranked by risk removed per hour of work. Each becomes an FR when it is workshopped.

1. **Close egress.** Once FR-6 lands, set the cloud Default environment's network to an allow list (GitHub, the
   mirror host, the Anthropic API, `conda.anaconda.org`, the Google APIs each project names) and narrow the Mac
   sandbox the same way, dropping `*.googleapis.com` and huggingface for named hosts. This replaces FR-2 item 4.
2. **Remove the Mac escape hatches.** Drop the two terminal allows, move the guard hooks and the checkbox plugin out
   of sandbox-writable paths, and make the hooks fail closed.
3. **Connector triage.** Every send, forward, share and delete tool asks first; Gmail forward and Drive share first.
4. **Least-privilege agent allows.** Replace `Bash(uv *)` and `Bash(git *)` with the named commands the gate uses,
   and keep `gh` inside the sandbox with a token scoped to the project's repos.
5. **Pin plugins and shared tools.** Plugins install from a tagged release, auto-update off; development's tools
   install by tag or commit, never from the head of main.
6. **Actions hygiene.** Pin every action by commit SHA, set `permissions: contents: read` on every workflow, and run
   zizmor (already in template-py's dev group) in every gate.
7. **Secret scan in the gate.** A pre-push secret scan in every repo, plus the existing no-secret-in-logs rule.
8. **Account layer (David).** GitHub fine-grained tokens per use, 2FA and branch protection on main, GCP IAM review
   of djdk-inc service accounts, key rotation for the stylist-data key.

## User workflows

### W1: An FR goes from ask to done

Starts when David asks for a feature. Ends when its FR reads `done` with a PR and two passing evals, or is flagged to
David as one line after three clean-room rounds.

```mermaid
flowchart LR
  A([David asks]) -->|the ask| W[Workshop · FR-22]
  W -->|FR in the template, reviewed with David| S[Sign-off before build · FR-30]
  S -->|signed-off FR| P
  W -->|outcome · workflow · substrate · owner inputs| P[(PRODUCT.md FR)]
  P -->|fixture eval · live eval paths| E[Two evals · FR-23]
  P --> G[Gate: frlint · FR-24]
  G -->|green| B[Build one FR group per branch · FR26]
  B --> C[Clean room ≤ 3 rounds · FR-25]
  C -->|met| D([FR done: PR + both evals])
  C -->|3 rounds unmet| F([one line to David])
```

### W2: Fanned-out work reaches the cloud and the Mac without a message

Starts when a project lead starts or splits work. Ends when every FR group runs in its own session and every Mac
step has an answer, with no message sent to a Mac session and no permission card in Duet.

```mermaid
flowchart LR
  L([project lead]) -->|groups: FRs · branch · touches · depends · substrate · devices| M[Manifest · FR-27]
  M -->|fanout manifest pending| S[one cloud session per group]
  S -->|Mac step: macjob enqueue| Q[Mac queue · FR-29]
  Q -->|job on its own branch| W[Mac root worker]
  W -->|Chrome · Pixel · screen| D[Device lease · FR-28]
  D -->|run main's entry| A[answer note]
  A -->|macjob wait| S
```

### W3: A finished branch lands without a live Claude process

Starts when David or a session queues finished branches. Ends when each branch is landed, skipped as already landed,
or marked FAILED with its log, and a device that is not ready was reported once.

```mermaid
flowchart LR
  Q([queue file: branch · live eval]) -->|landq install| L[launchd agent · FR-31]
  L -->|landq run| B[rebase · sync · skip_live check]
  B -->|code changed| D{device ready?}
  D -->|no: one WAITING line + notification| D
  D -->|yes| E[live eval, up to 3 tries]
  B -->|docs only| P
  E -->|PASS| P[push · PR · land]
  E -->|FAILED + log| N([next branch])
  P --> N
```

## Owner inputs

What only David can give, gathered when each FR is workshopped. Each FR's **Owner inputs:** names the numbers it
needs; each item says `waiting` or `given`.

1. **Default environment setup script** gets the whole of `setup.sh` appended below its existing lines (FR-2 setting 1): waiting.
2. **A "Scheduled runs" environment** listing every djdk-inc repo, with the same setup script, and every repo-touching trigger pointed at it (FR-2 setting 2): waiting.
3. **A network secret** of type "GCP access token (with Service Account Key)" for `secretmanager.googleapis.com` and `www.googleapis.com` with the stylist-data key, and Secret Accessor for that account in djdk-inc (FR-2 setting 3): waiting.
4. **The Mac job worker** (FR-29): run `uv tool install git+https://github.com/djdk-inc/development`, write `~/.config/macjobs/worker.toml` (`devices = ["chrome", "pixel", "mac-screen", "compute"]`, `repos` = the active project repos, `paused` = the paused ones), then run `macjob install` once: waiting.

## Feature requests

### FR-30: A feature is workshopped with David before it is built

**Outcome:** When David asks for a feature in any djdk-inc repo, he gets an FR in [template-py's FR template](https://github.com/djdk-inc/template-py/blob/main/PRODUCT.md#format) that he signed off before any build, and a push of that FR missing its design fields fails the gate.
**Status:** building · **PR:** none yet · **Eval:** `frlint/tests/test_frlint.py` · **Live eval:** `frlint/live.py` over the real djdk-inc checkouts (read-only)

**Workflow** (W1): David asks, Claude workshops the FR with him, he signs off, the build starts.
1. David asks for a feature in the main chat.
2. Claude writes the FR in the template and walks him through it, one review item at a time.
3. David signs off; the FR's status moves to `building` and the build starts.
- Your touch points: the workshop conversation and one sign-off per FR

**Nouns and verbs**
- FR template: the `### Format` block of [djdk-inc/template-py `PRODUCT.md`](https://github.com/djdk-inc/template-py/blob/main/PRODUCT.md#format).
- Directive 46: [`directives/46-fr-workshop.md`](directives/46-fr-workshop.md), the review order and its rules.
- frlint: [`frlint/__init__.py`](frlint/__init__.py), run by [`.githooks/check`](.githooks/check) on every push and by template-py's `scripts/gate.py`.
- reads: frlint parses each FR heading's fields in the list shape (`- **Name:** value`) or the template shape (`**Name:** value`, `**Name** (note)` with a body, several fields on one line split by ` · `).
- Edge cases: an existing FR in the list shape → checked exactly as before; a template FR at `open` → needs no design fields yet; a template FR at `workshopped` with `Eval: none yet` → a gap; a Dependencies item with no mark → a gap; `owner input 3` named in Dependencies but not listed → a gap.

**How it works** (3 to 5 sentences, plain words)

An FR with a Dependencies or Scope field is read as the template shape. frlint then needs Outcome, Workflow, Acceptance, the Status line's four fields, Dependencies and Scope, and once the status is workshopped, building or done also Nouns and verbs, How it works, System and data flow and the Eval block. The list shape keeps its old contract, so no repo's existing FRs change. Directive 46 states the review and the rules frlint cannot read: sign-off, least scope, proper names with links, no approval step for David.

**System and data flow:**

```mermaid
flowchart LR
  A([David asks]) -->|the ask| W[Workshop · directive 46]
  W -->|FR in the template| P[(PRODUCT.md)]
  P -->|fields by shape| L[frlint]
  L -->|gaps · exit code| G[.githooks/check pre-push gate]
  G -->|green| B([build starts after sign-off])
```

**Acceptance** (each one checkable)
1. template-py's `### Format` block is the approved template, and directive 46 states the review order, sign-off, scope, proper-noun and no-approval rules.
2. `frlint` passes a filled template FR and flags each missing template field, a workshopped FR with no fixture eval, an unmarked dependency and an unlisted owner input.
3. Every djdk-inc repo's PRODUCT.md lints the same before and after the change.

**Eval** (Inspect AI)
- Dataset: recorded PRODUCT.md fixtures in [`frlint/tests/test_frlint.py`](frlint/tests/test_frlint.py), list and template shapes.
- Solver: `frlint` on each fixture.
- Scorer: the gap keys it returns and its exit code.
- Live: [`frlint/live.py`](frlint/live.py) over every sibling djdk-inc checkout, read-only.
- Clean room: judge: a blind agent writes a randomized FR from the template and the judge checks frlint's verdict against the template's rules.

**Dependencies:** none

**Scope:** frlint's template shape and its tests, directive 46, and template-py's `### Format` block.

### FR-1: Sessions prove their access before they work

- **Outcome:** every cloud session knows within seconds of starting, with no model tokens spent, whether it can read and push each repo it needs, has its tools and deps, and can reach each secret, and a session that cannot says exactly what is missing in one line per problem instead of starting work that cannot land.
- **Workflow:** start a session → setup script installs `preflight` and deps (`setup.sh`) → SessionStart hook runs `preflight --hook` → green: work; red: report the lines, start no repo work → access fixed → new session on the branch.

```mermaid
flowchart LR
  A[session or run starts\nrepos attached] --> B[setup.sh\ncheckouts → uv/bun deps\n+ preflight installed]
  B --> C[SessionStart hook\npreflight --hook]
  C -->|reads| D[(preflight.toml\nrepos · tools · secrets)]
  C -->|probes| E[(GitHub: ls-remote, receive-pack probe,\ngh api permissions)]
  C -->|probes| F[(network secrets / Secret Manager\nmetadata only)]
  C --> G{verdict}
  G -->|PASS| H[repo work]
  G -->|FAIL lines| I[report missing access\nno repo work]
```

- **Why:** on 2026-12-13 about ten one-time cloud runs failed before doing any work: GitHub 403 "not enabled for this session", `git clone` "could not read Username", an invalid GH_TOKEN, gcloud with no account. Each burned a session to find out.
- **Acceptance:**
  - A session whose repo is unattached, whose token is invalid, or whose repo is read-only gets a red line naming the repo and the fix.
  - `gh auth status` calling a working proxied token invalid does not fail preflight.
  - A missing or old tool, a stale venv, and a secret with no working route each give a red line; no secret value is read or printed.
  - The setup script never fails a container and leaves every checkout's deps installed.
  - Every project repo runs `preflight --hook` at SessionStart.
- **Status:** open (preflight, setup script and directive done, clean-room and judge findings fixed; SessionStart hook in template-py and 10 of 11 project repos; stylist waits on its gate, whose browser and model downloads come from the mirror once it hosts them)
- **PR:** https://github.com/djdk-inc/development/pull/14, https://github.com/djdk-inc/development/pull/18
- **Eval:** `preflight/tests/test_cases.py` (cases `preflight/cases.toml`), `preflight/tests/test_setup.py`
- **Source:** David, voice call, 2026-12-13 (directive 35)

### FR-2: Sessions start with the repos, tools and secrets they need

- **Outcome:** no session or scheduled run starts repo work without its repos attached, a git and gh new enough for the gate, and a working route to each secret, so the blocks of 2026-12-13 (GitHub 403 in runs, git 2.43 failing `land`, Secret Manager unreachable) cannot recur; whatever only David can set is one short ordered list.
- **Substrate:** cloud, owner (environment settings only David changes)
- **Owner inputs:** 1, 2, 3
- **Workflow:** David sets the environment once (setup script, repositories, network secrets) → each fresh container runs `setup.sh`: git 2.56.1 and gh 2.107.0 from conda-forge when git is below 2.45, deps, `preflight` → SessionStart runs preflight, which fails on a missing repo, a tool below its `preflight.toml` floor or a secret with no route → repo work runs only in sessions started with their repos (project tasks, or runs in an environment listing the repos).
- **Why:** every `create_trigger` run that night got no repository, since the tool takes none and the Default environment lists none; `land` needs git 2.45 for `cherry-pick --empty=drop` and containers ship 2.43; the Ubuntu PPA and GitHub release pages are blocked, conda.anaconda.org is open.
- **Project threads:** a thread started from a project runs in Anthropic's default cloud environment (`CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE=cloud_default`), not in David's Default environment, so its setup script never runs; it starts in the folder above the checkouts, so no repo's SessionStart hook runs either. On 2026-12-13 such a thread found git 2.43 and no `frlint`, `land` or `mirror`. The thread runs `bash development/preflight/setup.sh` from that folder itself, first (directive 35), and preflight in a cloud session that setup never ran in is red with that command.
- **Settings only David changes, in order:**
  1. In the Default environment's setup script, append the whole of `setup.sh` below the existing lines (keep the in-flight lines).
  2. Create one environment for scheduled runs (say "Scheduled runs") with every djdk-inc repo in its Repositories list and the same setup script; point every repo-touching trigger at it.
  3. Add a network secret of type "GCP access token (with Service Account Key)" for `secretmanager.googleapis.com` and `www.googleapis.com` with the stylist-data service account key, and grant that account Secret Manager Secret Accessor in djdk-inc.
  4. Leave the Default environment's network unrestricted; if it is ever restricted, allow `conda.anaconda.org`.
- **Acceptance:**
  - A fresh container with git 2.43 ends its setup with git 2.45 or newer on PATH and gh present, in under a minute.
  - Preflight fails a session whose git or gh is below its floor, naming the tool and floor.
  - development's full gate passes in a cloud session after setup.
  - A run started without its repos gets a red line naming the repo and how to attach it.
  - A cloud session whose environment ran no setup script gets a red preflight line naming the exact setup command.
  - No secret value is printed, logged or committed.
- **Status:** open (built: setup installs git and gh, floors in preflight.toml, directive 36; waits on David's settings 1 to 3)
- **PR:** https://github.com/djdk-inc/development/pull/14, https://github.com/djdk-inc/development/pull/18
- **Eval:** `preflight/tests/test_cases.py` (cases `preflight/cases.toml`), `preflight/tests/test_setup.py`; development `.githooks/check` green in a cloud session with the installed git
- **Source:** David, voice message, 2026-12-13 (directive 36)

### FR-3: Every dependency comes from one approved set

- **Outcome:** every Python and TypeScript package any djdk-inc repo, hook, tool or image installs, dev tools included, is an exact version with its sha256 listed in one approved set in development, and a lock that names anything outside it fails the pre-push gate.
- **Group:** mirror
- **Workflow:** dependency change (see FR-4) → `mirror check` in each repo's gate reads `uv.lock` / `bun.lock` → compares to `mirror/approved.jsonl` → green, or one red line per unapproved package.

```mermaid
flowchart LR
  L[(uv.lock / bun.lock
name · version · sha256)] --> C[mirror check
in pre-push gate]
  A[(development
mirror/approved.jsonl
name · version · sha256 · scan · approved_at)] --> C
  C -->|all listed| G[push proceeds]
  C -->|any missing| R[red line per package
run mirror promote]
```

- **Why:** audit risks 1 and 2: 12 Python and 2 bun locks take whatever the public registries serve, and five locked versions carry known advisories today.
- **Acceptance:**
  - The set is seeded from today's locks with requests, mcp, opentelemetry-api, wcmatch and zod moved to fixed versions, and every repo's lock is regenerated against it.
  - A lock with a package or version missing from the set, or a different sha256, fails the gate naming each one.
  - Dev and tool dependencies count the same as runtime ones.
- **Status:** open (partly done: `mirror check` and `mirror seed` built, approved set seeded from all 14 locks with requests 2.34.2, semgrep 1.188.0 (opentelemetry-api 1.45.3) and zod 4.6.7; mcp 1.29.0 and wcmatch 8.5.2 pulled on 2026-12-22 and replaced by mcp 1.30.0 and wcmatch 13.0.2 through a uv override over semgrep's pins (no advisory is ever accepted); rollout to every repo's gate in progress)
- **PR:** none yet
- **Eval:** `mirror/tests/test_mirror.py`; `mirror check` green on every repo's main
- **Source:** David, voice call, 2026-12-13: "an internal package mirror of secure validated versions that have been approved, declared free of CVEs"

### FR-4: A version enters when it is healthy, with no human step

- **Outcome:** a lock uses the newest stable version its constraints allow that has no known advisory or malware report, is not yanked, and has a recorded sha256; promotion approves it with its whole dependency closure the moment those checks pass, and anything that fails is refused with the failed check named. No age hold, no override, no one approves by hand.
- **Group:** mirror
- **Workflow:** change a dependency → `uv lock` / `bun install` resolve the newest stable version → `mirror promote <lock>` checks the closure: OSV and registry advisories (including `MAL-` malware entries), yanked flag, served by the registry, lock hash served → pass: recorded in the approved set → fail: one line per refused version, nothing written; exclude that version and relock.

```mermaid
flowchart LR
  L[uv lock / bun install
newest stable version] --> P[mirror promote LOCK]
  P --> S{each version:
served?
not yanked?
no advisory or MAL-?
lock hash served?}
  S -->|all pass| W[(approved set)]
  S -->|any fail| X[refused: failed check named;
exclude the version, relock]
```

- **Why:** advisory, malware, yank and hash checks keep unhealthy versions out; the owner chose healthy over newest and dropped the 7-day age hold, which had held fixes back and asked him for approvals.
- **Acceptance:**
  - A version with a known advisory or malware report is refused, naming it; a yanked, pulled or hash-mismatched version is refused, naming the check.
  - A version published today is approved once its checks pass.
  - `mirror promote` takes no `--override` and no `--days`.
  - The closure is approved whole or not at all.
- **Status:** open
- **PR:** none yet
- **Eval:** `mirror/tests/test_promote.py`
- **Source:** David, voice call, 2026-12-22: "tear out the cooldown entirely and just replace it with ... the latest stable, scanned, approved, healthy ... package. So instead of trying to always hit the top of the latest packages, we just get whatever is ... last approved and healthy." (The 7-day cooldown this replaced was never his words: it was added under a Dec 13 source that did not say it.)

### FR-5: The mirror serves only approved files

- **Outcome:** a private Python index and npm registry in Google Artifact Registry (project djdk-inc, us-central1) serve exactly the approved set, so an install of anything unapproved fails at the source, whoever runs it.
- **Workflow:** promotion (FR-4) uploads into standard repos `approved-python` and `approved-npm` → clients read with a read-only identity → a nightly job compares repo contents with `approved.jsonl` and removes or reports drift.
- **Why:** the gate (FR-3) only covers what is committed; the mirror also covers ad-hoc installs, images and tools, and lets public registry egress close (roadmap 1).
- **Options weighed (2026-12-13):**
  - **Artifact Registry standard repos, fed by promotion (chosen):** managed, in djdk-inc beside Secret Manager and Cloud Run, IAM read and write split, native uv and bun support. A few GB of packages costs about $1 a month in storage plus egress to cloud sessions; about 2 to 3 days of agent work.
  - **Self-hosted devpi plus Verdaccio on Cloud Run with GCS:** same outcome, two servers to patch and keep up, cold starts or an always-on instance at roughly $10 to $20 a month; about a week, then ongoing upkeep.
  - **Hash-pinned allow list only, no mirror:** FR-3 alone, about a day, near zero cost, but installs still reach public registries, so ad-hoc installs and egress stay open. Kept as the first step, not the end state.
  - **Commercial firewall registries (Artifactory, Cloudsmith, Socket-style):** strongest malware feeds, but a paid plan and a vendor in the path; not priced today.
- **Acceptance:**
  - `uv pip install` or `bun add` of an unapproved package against the mirror fails; an approved one installs with its hash verified.
  - Only the promotion account can write; a write with a reader token is refused.
  - The nightly drift check reports any file present without an approval, or approved but missing.
- **Status:** open
- **PR:** none yet
- **Eval:** none yet (planned: read-only probe of the real mirror: one approved install, one unapproved refusal, one reader write refusal)
- **Source:** David, voice call, 2026-12-13

### FR-6: Every repo and session installs from the mirror

- **Outcome:** every repo, template-py's default, the cloud setup script, the Mac and each container image resolve packages only from the mirror, and a full install still succeeds with pypi.org and registry.npmjs.org unreachable.
- **Workflow:** template-py and every project carry the mirror as their only index (`[[tool.uv.index]] default = true`, `bunfig.toml [install] registry`) → `setup.sh` and SessionStart get a short-lived reader token (environment network secret on the mirror host in the cloud, `gcloud auth print-access-token` on the Mac) → `preflight` fails a session that cannot reach the mirror.
- **Why:** an approved set that a session can bypass by reaching the public index protects nothing.
- **Acceptance:**
  - Every repo's `uv sync --frozen` and `bun install --frozen-lockfile` pass in a cloud session with the public registries blocked.
  - A new repo made from template-py points at the mirror with no extra step.
  - Preflight names a missing or expired mirror token in one line, and no token value is printed or committed.
- **Status:** open
- **PR:** none yet
- **Eval:** none yet (planned: cloud session with public registries blocked runs every repo's frozen install)
- **Source:** David, voice call, 2026-12-13

### FR-7: Approved versions are rescanned every day

- **Outcome:** within 24 hours of an advisory being published against an approved version, David learns which repos use it and a promotion of the fixed version is ready, and the vulnerable version can no longer be newly locked.
- **Workflow:** daily job scans `approved.jsonl` against OSV and the registry advisory APIs → new hit: mark the version blocked, promote the fixed version through FR-4, open one branch per affected repo with the bumped lock → report in the morning brief.
- **Why:** audit risk 2: today's five advisories went unseen because no repo scans dev deps and four repos scan nothing.
- **Acceptance:**
  - A version newly marked vulnerable fails FR-3's gate for any lock that adds it, and is listed with every repo that still holds it.
  - The fix branch for each affected repo passes its gate.
  - A day with no new advisories produces no message.
- **Status:** open
- **PR:** none yet
- **Eval:** none yet (planned: plant an approved version with a real past advisory and check the report and branches within one run)
- **Source:** David, voice call, 2026-12-13

### FR-8: No unlocked installs anywhere

- **Outcome:** no code, hook, doc command, image or agent allow in any repo installs a package outside a lockfile, and the gate refuses one.
- **Group:** pins
- **Workflow:** gate check scans tracked files for `uv run --with`, `uvx`, `uv tool install` from git heads, `pip install` without `--require-hashes`, `bunx`/`npx`, `curl … | sh` and `:latest` images → each found is replaced by a locked dependency, a pinned tool, or a digest.
- **Why:** audit risk 3: seven places install whatever is newest, several at every session start.
- **Acceptance:**
  - The seven places in risk 3 are gone or locked, and `Bash(bunx *)` is no longer pre-allowed.
  - Adding any of the patterns above to a tracked file fails the gate with the file and line.
- **Status:** open
- **PR:** none yet
- **Eval:** none yet (planned: gate case per pattern, plus a scan of every repo's main showing zero hits)
- **Source:** David, voice call, 2026-12-13

### FR-9: Tools and images are pinned and verified

- **Outcome:** every tool a session or image installs (uv, bun, Claude Code CLI, git and gh from conda-forge, development's own tools, container base images) is a fixed version checked against a recorded checksum or digest before it runs.
- **Group:** pins
- **Workflow:** `preflight.toml` and each image builder name version and sha256 or digest → setup and builds verify before install → preflight fails a tool whose version or hash differs.
- **Why:** audit risks 3 and 8: the Claude CLI image step pipes an install script, restaurants uses `uv:latest`, and development's tools install from the head of main.
- **Acceptance:**
  - Base images are referenced by digest; tool downloads are hash-checked; development tools install from a tag.
  - A tampered download fails setup or the build, naming the tool.
- **Status:** open (partly done: `setup.sh` installs development's tools from the commit `preflight.toml` `[devtools]` pins, their dependencies from that commit's `uv.lock` with hashes, and preflight is red when the installed commit differs from the pin)
- **PR:** none yet
- **Eval:** none yet (planned: build each image and run setup with one planted wrong hash; both fail)
- **Source:** David, voice call, 2026-12-13

### FR-10: A red preflight reports at the start

- **Outcome:** a session whose preflight is red reads the fix lines at its first step and reports them; preflight never denies a tool call (directive 35).
- **Workflow:** SessionStart runs `preflight --hook` → it records the verdict in the worktree's `<git dir>/preflight/` and prints the red lines into the session's context → the session reports what it cannot fix.
- **Why:** on 2026-12-13 sessions started green-looking and failed late. The PreToolUse guard built to stop this blocked legitimate work, and DK removed it on 2026-12-13: "This is a silly guard."
- **Acceptance:**
  - The red lines hold every red check with its fix.
  - A green rerun clears the state; warn-only results never count as red.
  - No PreToolUse hook reads the state.
- **Status:** done
- **Eval:** `preflight/tests/test_cases.py`
- **Source:** David, 2026-12-13: "I think we should just remove the guard."

### FR-11: Every new repo starts green

- **Outcome:** a repo made from template-py runs preflight and the cloud setup from its first session, with git and gh floors set, and template-py's own gate fails if any of that goes missing.
- **Workflow:** new repo from template-py → `.claude/settings.json` carries the SessionStart preflight hook, `preflight.toml` carries the floors (uv, git 2.45, gh) → first cloud session: setup.sh (FR-2) installs tools, preflight is green → template conformance tests keep it that way.
- **Why:** of 13 repos, 11 needed a rollout PR on 2026-12-13 to get the hook; each new project would repeat that.
- **Acceptance:**
  - template-py ships the hook and `preflight.toml` with uv, git and gh floors; a conformance test fails when any is removed.
  - A fresh copy of template-py in a cloud session passes preflight with no edits.
  - Every existing project repo matches template-py's hook and guard (rollout as in FR-1).
- **Status:** open (template-py carries it; medbot, shopping, reimbursement-bot, groceries and in-flight have the guard; harvester waits on a failing FR26 test that reads the finances checkout; stylist waits on its model and browser setup)
- **PR:** https://github.com/djdk-inc/template-py/pull/15, https://github.com/djdk-inc/template-py/pull/17, https://github.com/djdk-inc/medbot/pull/15, https://github.com/djdk-inc/shopping/pull/26, https://github.com/djdk-inc/reimbursement-bot/pull/10, https://github.com/djdk-inc/groceries/pull/30, https://github.com/djdk-inc/in-flight/pull/6
- **Eval:** template-py `tests/conformance/test_preflight.py`; preflight run on a fresh copy of template-py here
- **Source:** David, 2026-12-13 (as FR-10)

### FR-12: Each project has its own identity and secrets

- **Outcome:** each project reaches only its own secrets and data, through its own service account, and the environment settings David applies for it are printed by a tool, not written by hand.
- **Workflow:** a project's `preflight.toml` names its service account and the secrets it needs (`[identity]`, `[[secret]]`) → `preflight spec` prints the exact settings: the environment name, its repositories, one network secret per host with that account's key, and the Secret Manager grants (Secret Accessor on that project's secrets only) → David applies them → preflight in that environment shows each secret's route green.

```mermaid
flowchart LR
  P[(each repo's preflight.toml
identity · secrets · hosts)] --> S[preflight spec]
  S --> E[settings for David
env name · repos · network secret per host
· Secret Accessor grants]
  E --> D[David applies]
  D --> R[preflight in that env:
secret routes green]
```

- **Why:** today every project's secrets would ride on one shared key (stylist-data) in the Default environment, and the Default environment already holds a GitHub token as a network secret, which directive 36 forbids. Least privilege (directive 37) needs one identity per project.
- **Acceptance:**
  - `preflight spec` reads every checkout's `preflight.toml` and prints one block per project: account `<project>-agent@djdk-inc.iam.gserviceaccount.com`, its secrets named `<project>-<name>`, the hosts, and the grants; no secret values.
  - A project's config may only name secrets with its own prefix; the gate fails otherwise.
  - Preflight reports a route green only through the project's own identity.
- **Status:** open (prefix check and `preflight --spec` built; waits on David applying the printed settings)
- **PR:** https://github.com/djdk-inc/development/pull/21
- **Eval:** `preflight/cases.toml` spec cases; `preflight spec` over the 13 checkouts here, read against directive 37
- **Source:** David, voice call, 2026-12-13 (secrets, least privilege), and as FR-10

### FR-13: Scheduled runs get their repos

- **Outcome:** every repo-touching scheduled run starts with its repos attached and the same setup and preflight as a session, so no trigger fails with GitHub 403 again.
- **Workflow:** each project's environment from FR-12 lists its repo plus development and carries the setup script → its triggers point at that environment → cross-repo runs (rollouts, health checks) point at one "Fleet" environment listing every repo and no secrets → preflight in the run is green, or the run reports its red lines and stops (FR-10).
- **Why:** every one-time trigger on 2026-12-13 ran in the Default environment, which lists no repositories, and got 403 or "could not read Username".
- **Acceptance:**
  - `preflight spec` prints the Fleet environment and each project's trigger environment.
  - A trigger fired in its project environment clones its repo and passes preflight.
  - A trigger fired with no repos stops at preflight with the attach line.
- **Status:** open (Fleet and per-project environments printed by `preflight --spec`; waits on David's settings, then one fired trigger each)
- **PR:** https://github.com/djdk-inc/development/pull/21
- **Eval:** after David applies the settings, one fired trigger per environment, its preflight output read back
- **Source:** David, 2026-12-13 (as FR-10)

### FR-14: Steps that need a device say so up front

- **Outcome:** no cloud session plans on a shared device; preflight names the substrate this session is (cloud, Mac) and, for each device a repo's steps need (the Mac, the Pixel, a signed-in Chrome), whether it is here, so device steps go to the Mac queue at once instead of failing mid-run.
- **Workflow:** `preflight.toml` lists `[[needs]]` (device, probe command, which steps) → preflight prints `substrate: cloud` and one line per need: here, or "not here; run <steps> through the Mac queue" → the session plans around it.
- **Why:** groceries (Pixel), airline check-in (phone, Mail, Photos) and Stylist (likeness photos) have steps that cannot run in the cloud; sessions found that out by failing.
- **Acceptance:**
  - A need whose probe fails prints a warn line naming the device, the steps and the Mac queue, and never fails the verdict.
  - The substrate line is right on Linux cloud and on macOS.
  - groceries, airline-check-in and stylist declare their needs.
- **Status:** open (substrate line and `[[needs]]` built; groceries and stylist declare theirs in the rollout)
- **PR:** https://github.com/djdk-inc/development/pull/21
- **Eval:** `preflight/cases.toml` needs cases; preflight in groceries here, showing the Pixel line
- **Source:** David, voice call, 2026-12-12 (directive 33, the Mac is scarce) and 2026-12-13 (as FR-10)

### FR-15: Every run leaves a replayable trace

- **Outcome:** every run of a project made from template-py writes one trace in one versioned format (`traces/1`): its command and inputs, every external read with the value it got, every tool and model call with its arguments and result, its clock, and its output and outcome, with names, phone numbers, street addresses, emails and codes replaced at capture time, so any past run can be replayed offline without the phone, sheet or account it read.
- **Group:** traces
- **Workflow:** a command runs through `traces.run` → its code reads and acts only through the recorder (`rec.read`, `rec.call`, `rec.now`) → each value passes the redactor before it is kept → the run ends (ok, fail or crash) → one file `<traces dir>/<run id>.json`.

```mermaid
flowchart LR
  C[command runs
traces.run] --> R{recorder}
  R -->|rec.read: source · key| X[(external state
phone · sheet · API)]
  R -->|rec.call: tool · args| T[(tools · models
side effects)]
  R -->|rec.now| K[clock]
  X & T & K --> D[redactor
names · phones · addresses
emails · codes → placeholders]
  D --> F[(traces dir/run id.json
format traces/1 · frs + versions
reads · calls · output · outcome)]
```

- **Why:** in groceries, 459 of 466 past runs could not be replayed: each command recorded a different shape or nothing, so mining them into evals (groceries FR-017) found almost nothing to run.
- **Acceptance:**
  - A traced run writes one `traces/1` file that holds its inputs, each read and call in order, its clock, output, outcome and the FR ids and versions it exercised.
  - A run that fails or crashes still writes its trace, with the outcome and the error.
  - Planted names, phone numbers, street addresses, emails, verification codes, card numbers and secrets in inputs, reads, call results and output never appear in the trace; the same value always gets the same placeholder within a trace.
  - Prices, times, quantities and product names are kept as they are.
  - The trace keeps a keyed hash of each redacted value, never the key or the value, so replay can tell a changed value from the same one.
  - A name that appears only in free text, with no record or names list to learn it from, is the one known gap, and docs/traces.md lists it.
- **Status:** open (partly done: built and gate-green; the eighth blind round found ten gaps, all fixed and tested in e6c88be, not re-judged)
- **PR:** https://github.com/djdk-inc/template-py/commit/66d3a01e30, https://github.com/djdk-inc/template-py/commit/e6c88bede6
- **Eval:** template-py `tests/e2e/test_fr_7_traces.py`
- **Source:** David, 2026-12-13: "structurally fix these and backport them into development / default environment / template-py"

### FR-16: Traces replay against the current build as eval cases

- **Outcome:** `traces replay` re-runs a random sample of 2 traces by default (every trace with `--all`) against the current build in shadow mode, with reads, calls and the clock served from the trace and no write reaching the world, and reports each trace as pass, fail (with the first divergence), re-record (an FR it exercised changed version on purpose), changed (a recorded failure the build no longer repeats) or not replayable (with the reason); only a fail exits non-zero.
- **Group:** traces
- **Workflow:** an FR's behaviour changes on purpose → its `**Version:**` line in PRODUCT.md goes up → `traces replay` reads each trace's FR versions against PRODUCT.md → traces of a changed FR are listed to re-record, never run as failures → the rest run in shadow → counts per status and per FR.

```mermaid
flowchart LR
  P[(PRODUCT.md
FR · Version)] --> V{trace's FR versions
= current?}
  T[(traces dir
traces/1 files)] --> V
  V -->|no| RR[RE-RECORD
not a failure]
  V -->|yes| S[shadow run
reads · calls · clock from the trace
no side effect runs]
  S --> C{same reads, calls,
output, outcome?}
  C -->|yes| PASS
  C -->|no, positive trace| FAIL[FAIL: first divergence]
  C -->|no, negative trace| CH[CHANGED]
```

- **Why:** in groceries, FR-015's intended behaviour change broke 6 recorded replay targets, which then read as regressions until someone retired them by hand.
- **Acceptance:**
  - An unchanged build passes every replayable trace, and no recorded call runs its side effect.
  - A planted change in what the build reads, calls or outputs fails the trace, naming the first divergence.
  - Raising an FR's version turns exactly the traces that name it into re-record, with exit 0.
  - A trace in an unknown format, or naming a command the build no longer has, is not replayable with its reason.
  - A negative trace passes when the build fails the same way, and is changed, not failed, when it no longer fails or fails further on; a different read or call, or a crash where the trace failed cleanly, is still a fail.
  - On a machine that holds the trace key, a build that sends a changed constant where the trace sent a personal value fails, and an unchanged build passes even when a redacted word also appears in plain data.
  - Commands pass personal values along without parsing them; a build that cuts inside one or rebuilds it from parts fails. A build that only changes its case, or splits a value at a character its placeholder lacks (an email at @), is not caught, and the docs say so.
  - Reads, calls and clock reads keep one order for the whole run; a build that makes them in another order fails.
- **Status:** open (partly done: built and gate-green; the eighth blind round found ten gaps, all fixed and tested in e6c88be, not re-judged)
- **PR:** https://github.com/djdk-inc/template-py/commit/66d3a01e30, https://github.com/djdk-inc/template-py/commit/e6c88bede6
- **Eval:** template-py `tests/e2e/test_fr_7_traces.py`
- **Source:** David, 2026-12-13 (as FR-15)

### FR-17: Past runs are mined into eval cases

- **Outcome:** `traces mine` turns a project's past run records, through a small adapter the project writes, into `traces/1` cases labelled positive or negative, redacted the same way, and prints how many are replayable, how many are not and why, and how many cover each FR, so the replayable share is a number in every report.
- **Group:** traces
- **Workflow:** past run records → project adapter (`module:function`) yields each run's label, FRs and either a full trace or the reason it cannot be one → redactor → `traces/1` files → `traces report` counts by status, reason and FR.
- **Why:** mining past runs was done once per project by hand (groceries FR-017), and the not-replayable share showed up only at the end.
- **Acceptance:**
  - Every past run appears once, as a replayable case or a not-replayable one with its reason.
  - On groceries' real runs, read-only, the labels agree with groceries' own FR-017 mining and no personal detail appears in the mined cases.
  - The report gives counts by status, by reason and by FR.
- **Status:** done (met in blind rounds 6 and 7; groceries' 66 past runs on the cloud copy all mine with labels matching FR-017; the newest runs on the Mac are not mined yet)
- **PR:** https://github.com/djdk-inc/template-py/commit/66d3a01e30, https://github.com/djdk-inc/template-py/commit/e6c88bede6, https://github.com/djdk-inc/groceries/commit/0d416e1
- **Eval:** template-py `tests/e2e/test_fr_7_traces.py` (synthetic); groceries' runs through `groceries/src/python/groceries/evals/traces_adapter.py` (real, on the Mac)
- **Source:** David, 2026-12-13 (as FR-15)

### FR-18: New projects record traces from day one

- **Outcome:** every project made from template-py records traces from its first run and replays them in its evals, and mining past runs into eval cases is a standard step of every project that has runs from before.
- **Group:** traces
- **Workflow:** new repo from template-py → its commands run through `traces.run` → `evals` replay the traces corpus → an FR change bumps its version → existing projects mine their past runs once (FR-17), then record natively.
- **Why:** each project invented its own recording and none could replay another's; groceries' replay covered 7 of 466 runs.
- **Acceptance:**
  - Directive 38 states the rule and enforcement.toml maps each bullet to its check.
  - template-py's example command runs through `traces.run`, and a conformance test fails if the trace library or its replay eval is removed.
- **Status:** open (partly done: directive 38 and template-py FR-7 landed; the eighth blind round met it with one minor gap, and its FR-7 fixes are not re-judged)
- **PR:** https://github.com/djdk-inc/template-py/commit/66d3a01e30, https://github.com/djdk-inc/template-py/commit/e6c88bede6, https://github.com/djdk-inc/development/commit/7a3cdd931e
- **Eval:** template-py `tests/conformance/test_traces.py`; `python -m enforcement` in development
- **Source:** David, 2026-12-13 (as FR-15)

### FR-19: Routine dev steps never prompt; risky ones still do

- **Outcome:** in a repo made from template-py, every command its own workflow runs (sync, test, lint, gate, commit, push a work branch, land, open and merge its own PR, delete its own merged branch, read PRs and runs) runs with no permission prompt, while destructive, exfiltrating, credential and supply-chain commands are denied or still ask; no allow rule grants arbitrary code (`Bash(uv *)`, `Bash(git *)`, `Bash(.venv/bin/*)`, `Bash(*)`).
- **Workflow:** agent runs a command → Claude Code checks template-py's `.claude/settings.json`: deny, then ask, then allow → routine commands match a named allow rule (or are built-in read-only) → risky ones match a deny or ask rule → the rest go to the auto-mode classifier or a prompt. `scripts/permits.py` replays the interrupt inventory (`tests/conformance/permissions.toml`) against the settings in the gate.

```mermaid
flowchart LR
  C[agent command] --> D{deny rule?}
  D -->|yes| X[denied: push main, force push,
hook bypass, secrets, uploads, repo delete]
  D -->|no| A{ask rule?}
  A -->|yes| P[prompt: new dependency,
settings self-edit]
  A -->|no| L{named allow rule
or read-only?}
  L -->|yes| R[runs, no prompt]
  L -->|no| K[classifier in auto mode,
prompt otherwise]
  I[(permissions.toml
inventory: command · category · expected)] --> V[scripts/permits.py replay
in the gate] --> S[(.claude/settings.json)]
```

- **Why:** "permissions - so many prompts to accept things" (David, 2026-12-13). The inventory from the 2026-12-12/13 sessions and template-py's HISTORY:

| # | Category | Example | Was | Now |
|---|----------|---------|-----|-----|
| 1 | Sync, test, lint, gate | `uv sync --locked`, `uv run --frozen pytest`, `scripts/gate` | allowed by `Bash(uv *)` | named allow |
| 2 | Branch work | `git commit`, `git push -u origin work/x`, `git worktree add` | allowed by `Bash(git *)` (also allowed any git config) | named allow |
| 3 | Merge own PR, land | `gh pr merge`, `land work/x` | classifier refused 7 times ("merging a PR no human approved") | allow rule + FR-20 |
| 4 | Delete own merged branch | `git push origin --delete claude/x` | prompt left a session waiting 8 h | named allow |
| 5 | Shared tool install | `uv tool install git+…development` | classifier refused | ask until FR-9 pins it |
| 6 | Create private repo | `gh repo create djdk-inc/x --private` | classifier refused | allow + FR-20 |
| 7 | New dependency | `uv add`, `uvx`, `npx`, `pip install` | allowed by `Bash(uv *)` | ask or deny (FR-4, FR-8) |
| 8 | Read PRs, runs | `gh pr view`, `gh run view` | allowed | allowed |
| 9 | Sandbox writes | uv cache, `~/.semgrep` | prompt or failure | `allowWrite` uv cache, semgrep env |
| 10 | Docs fetches | `WebFetch` on docs hosts | prompt | domain allow |
| 11 | Secrets and account | `gh auth token`, `gcloud secrets versions access` | allowed or prompt | deny |
| 12 | Exfiltration | `curl -T`, `curl … \| sh`, `gh gist create` | prompt | deny |
| 13 | Destructive git and repo | push to main, force push, `--no-verify`, `gh repo delete` | guard hook only | deny + guard |
| 14 | Settings self-edit | `.claude/settings.json`, `~/.claude/settings.json` | allowed | ask, deny |
| 15 | Cross-session messages from voice | Duet trusted-device cards | card per message | David-only (app rule) |
| 16 | Physical and consent | OAuth consent, macOS access, Pixel unlock, Chrome sign-in | David | David-only |

- **Acceptance:**
  - Every inventory case replays to its expected verdict (allow, ask, deny, prompt) against template-py's settings, in manual mode and in auto mode.
  - The gate fails on an allow rule that grants arbitrary code, or on a removed deny rule.
  - development's own settings pass the same replay for its workflow.
- **Status:** open (partly done: template-py baseline and replay, 133 of 133 cases after a blind clean room closed 7 bypass gaps; development's own settings wait on David, owner step 3)
- **PR:** [template-py#16](https://github.com/djdk-inc/template-py/pull/16)
- **Eval:** template-py `tests/conformance/test_permissions.py` (cases `tests/conformance/permissions.toml`); blind clean-room replay judged against this FR
- **Source:** David, 2026-12-13: "What can we do to structurally fix these and backport them into development / default environment / template-py"

### FR-20: The auto-mode classifier knows David's standing authorizations

- **Outcome:** auto-mode sessions stop refusing what David has already authorized (merging their own green PRs, landing, deleting their own merged branches, creating private djdk-inc repos, pinned development tools), and still refuse what he hasn't (public repos, deleting repos, credentials, spending).
- **Workflow:** the classifier reads the CLAUDE.md that loads at launch and `autoMode` from `~/.claude/settings.json` only (never a repo's settings) → template-py's `CLAUDE.md` is `@AGENTS.md`, so AGENTS.md's "Standing authorizations" section reaches the classifier → David's one-time `autoMode` block (environment: djdk-inc is trusted source control, GCP djdk-inc; allow: the authorizations above) is the firm fix.
- **Why:** every auto-mode refusal of 2026-12-12/13 was one of these: merging PRs (shopping, medbot, groceries), landing harvester, creating security-infrastructure, installing `land`. Claude Code blocks "merging a pull request no human has approved" by default, and `CLAUDE.md` read "Read AGENTS.md", so the classifier never saw the rules.
- **Acceptance:**
  - template-py's `CLAUDE.md` imports AGENTS.md and its tree check accepts that shim; AGENTS.md holds the standing authorizations and the steps that stay David's, written or approved by him (a session writing them was refused by the reviewer).
  - The `autoMode` block in `permits/OWNER-STEPS.md` passes `claude auto-mode critique` with no ambiguity findings (run on the Mac).
  - After David applies it, a cloud and a Mac session merge their own green PR without a refusal.
- **Status:** open (partly done: template-py CLAUDE.md imports AGENTS.md; the authorizations are David's, owner steps 1, 2 and 4)
- **PR:** [template-py#16](https://github.com/djdk-inc/template-py/pull/16)
- **Eval:** template-py `tests/conformance/test_tree_rules.py` (shim); a live merge in an auto-mode session after David applies the block
- **Source:** David, 2026-12-12: "you're allowed to always merge PRs"; 2026-12-13 (as FR-19)

### FR-21: What only David sets is one copy-paste list

- **Outcome:** the settings only David can apply (his `~/.claude/settings.json` on the Mac, the cloud environment's setup script) and the steps no setting can remove (consent screens, device unlocks, trusted-device cards) are one short numbered file of copy-paste blocks, and no agent edits those settings itself.
- **Workflow:** `permits/OWNER-STEPS.md` → David pastes each block → `claude auto-mode config` shows them → the next sessions' interrupt replay (`autonomy digest`) shows the drop.
- **Why:** each session that hit a prompt asked David separately; the fixes that live outside any repo had no single home.
- **Acceptance:**
  - Each block is valid JSON or shell, names the file it goes in, and changes nothing a repo already sets.
  - Each human-only step says why no setting can remove it.
- **Status:** open
- **PR:** none yet
- **Eval:** `permits/tests/test_owner_steps.py` (every block parses; the Mac and cloud blocks write the same rules); clean-room judge read
- **Source:** David, 2026-12-13 (as FR-19)

### FR-22: Every FR names where it runs and what only David can give

- **Outcome:** when an FR is workshopped, it leaves with its substrate (cloud, mac, device, owner, each but cloud with its reason) and every input only David can give (a login, a key, a device, an export, a decision) numbered in its project's one Owner inputs list, so no FR ends at "needs David" for something nobody planned for.
- **Workflow:** W1: Workshop
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** on 2026-12-12 and 13 many FRs stopped at "needs DK" late: shopping FR-8 (the real sheet's key), harvester FR-24 (Spotify consent), groceries (the Pixel), airline check-in (phone, Mail, Photos). Each input was found by the build failing, and nothing collected them in one place. FR-14 makes preflight say which devices a session has; this makes each FR say which it needs.
- **Acceptance:**
  - template-py's FR format has `Substrate:` and `Owner inputs:` lines and a `## Owner inputs` section, and directive 31 states both.
  - `frlint` flags an FR missing either, a substrate outside cloud, mac, device and owner, a non-cloud substrate with no reason, an owner substrate with no owner input, an input number not in the list, and a list item no FR needs or that says neither waiting nor given.
- **Status:** done
- **PR:** https://github.com/djdk-inc/development/commit/0a97bda247
- **Eval:** `frlint/tests/test_frlint.py` (recorded PRODUCT.md fixtures)
- **Live eval:** `frlint/live.py` over the real djdk-inc checkouts (read-only)
- **Source:** David, 2026-12-13: "What can we do to structurally fix these and backport them into development / default environment / template-py"

### FR-23: Every FR is proven on recorded fixtures in the cloud and live on the real system

- **Outcome:** every FR names two evals before it is built: one on recorded fixtures that any cloud session runs with no login, key or device, and one against the real system that says whether it is read-only or writes, and an FR is `done` only when both exist and pass.
- **Workflow:** W1: Two evals
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** with one `Eval:` line, FRs named either a fixture test (so the real system was never checked) or a live check only David's devices could run (so cloud sessions could not iterate). The fixture eval keeps the cloud build loop going; the live eval is the proof (directive 04, read-only first).
- **Acceptance:**
  - template-py's FR format has `Eval:` (recorded fixtures, cloud) and `Live eval:` (real system, read-only or writes) lines, and directive 31 states that done needs both.
  - `frlint` flags a missing `Live eval:`, a live eval that says neither read-only nor writes, a done FR with either eval `none yet`, an eval that names no file, and an eval path that does not exist, in this repo or in a sibling checkout it names.
- **Status:** done
- **PR:** https://github.com/djdk-inc/development/commit/0a97bda247
- **Eval:** `frlint/tests/test_frlint.py` (recorded PRODUCT.md fixtures)
- **Live eval:** `frlint/live.py` over the real djdk-inc checkouts (read-only)
- **Source:** David, 2026-12-13 (as FR-22)

### FR-24: A PRODUCT.md that breaks the FR contract fails the gate

- **Outcome:** a push whose PRODUCT.md has an FR missing any contract line, or naming an eval file that does not exist, is refused by the pre-push gate in development and in template-py, docs-only pushes included, while gaps recorded before the contract was enforced are listed in the repo and can only shrink.
- **Workflow:** W1: Gate
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** directive 31 and the template's FR format were prose; FRs drifted (harvester's early FRs carry no Outcome or Acceptance, stylist's §7 FRs have Status and Eval only) and nothing noticed.
- **Acceptance:**
  - `frlint [PRODUCT.md]` prints one line per gap (`FRn <field>: <problem>`) and exits 1 on any new gap or any fixed gap still listed in `[tool.frlint] known` in `pyproject.toml`.
  - development's `.githooks/check` runs it on every push, docs-only included; template-py's gate runs it whenever PRODUCT.md changes and in every full run.
  - Every cloud session has `frlint` on PATH, from `setup.sh`'s install of this repo.
  - On three real project repos, read-only, it reports gaps that are really there and sees every FR heading.
- **Status:** done
- **PR:** https://github.com/djdk-inc/development/commit/0a97bda247
- **Eval:** `frlint/tests/test_frlint.py` (recorded PRODUCT.md fixtures)
- **Live eval:** `frlint/live.py` over the real djdk-inc checkouts (read-only)
- **Source:** David, 2026-12-13 (as FR-22)

### FR-25: Clean rooms end in a verdict within three rounds

- **Outcome:** every FR's clean room ends within three rounds, met or flagged to David as one line naming what is still unmet; one judge can cover several FRs of a round, and every clean-room report is one line per FR (`FRn: one-liner, status`).
- **Workflow:** W1: Clean room
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** clean-room rounds had no stopping rule (groceries reached round 8), each FR got its own judge, and reports ran to pages.
- **Acceptance:**
  - Directive 39 states the round, the cap, the shared judge and the one-line report, and template-py's pickup instructions follow it.
  - `frlint` flags an open FR whose status counts more than three clean-room rounds.
- **Status:** open (partly done: directive 39 and frlint's 3-round cap landed; the live eval is the next real clean room under it)
- **PR:** https://github.com/djdk-inc/development/commit/0a97bda247
- **Eval:** `frlint/tests/test_frlint.py` (the cap cases)
- **Live eval:** none yet
- **Source:** David, 2026-12-13 (as FR-22)

### FR-26: A branch that builds more than one FR group never lands

- **Outcome:** when a session pushes or lands a branch that builds FRs of more than one group (a stack of groups, or two groups mixed in one branch), the gate refuses it and prints the split to make, one branch per group from main; FR groups are set on main in PRODUCT.md, so a building session cannot widen one.
- **Group:** frgroup
- **Workflow:** W1: Build
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** groceries stalled all day on 2026-12-13: one session carried FR8 rework and FR13 to FR17 as one stacked branch, every finding meant rebasing the stack, and one clean room at the end found about 15 issues (David: "that branch and situation will never happen again right?").
- **Acceptance:**
  - `frgroup` exits 1 when a branch's commit subjects, changed paths, PRODUCT.md lines or open FRs' `Touches:` reach more than one group, naming each group, its FRs and why; groups come from main, and a branch that changes an existing FR's group fails.
  - Docs-only branches, land's scratch tree and branches listed as `exempt` on main pass; no main to compare against fails closed.
  - development's pre-push hook and template-py's gate run it on every push, checking each pushed branch by its pushed name, and `land` ejects such a branch in a repo whose main has `[tool.frgroup]`.
  - Run read-only on the real djdk-inc checkouts, it flags groceries' stacked branches (work/fr-016-missed) and passes single-FR branches.
- **Status:** done (in the gates of development, template-py, medbot, shopping, trips, finances, restaurants, reimbursement-bot, airline-check-in, groceries, harvester and in-flight, each with its open branches exempt; stylist has neither frlint nor frgroup yet)
- **PR:** https://github.com/djdk-inc/development/commit/cbe15e6421, https://github.com/djdk-inc/development/commit/1c1c3f6831, https://github.com/djdk-inc/template-py/commit/93a8587275
- **Eval:** `frgroup/tests/test_frgroup.py` (synthetic repos), `land/tests/test_land.py` (land's ejection)
- **Live eval:** `frgroup/live.py` over the real djdk-inc checkouts (read-only)
- **Source:** David, 2026-12-13, main chat

### FR-27: Independent FR groups start as their own cloud sessions from day one

- **Outcome:** when a project lead starts or splits work, every independent FR group is listed in one validated fan-out manifest, and the coordinator starts one cloud session per group without reading the lead's thread, so no group waits behind another session's queue.
- **Starting rule:** one FR, one branch, one session, so a manifest group starts as one FR (David, 2026-12-13, voice call).
- **Group:** fan-out
- **Workflow:** W2: Manifest
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** on 2026-12-12 and 13 projects ran as one session each with long to-do lists; groups that could run at once waited, and the coordinator split them by reading threads (David, voice call, 2026-12-13: "fan this work out as much as we can aggressively").
- **Acceptance:**
  - `fanout manifest validate` refuses, one line per problem: an FR in two groups, overlapping `touches` with no `depends` path, a branch on the base, a device group with no shared device, compute named as a device, a leading-zero FR id, two lead groups, a started group with no session, a dependency cycle, an unknown key or an unfilled placeholder.
  - `fanout manifest pending` lists exactly the open groups whose dependencies are done, never the lead's own, and skips and fails on an invalid manifest.
  - Two concurrent `mark` calls both land; a `mark` that would break the manifest leaves the file unchanged.
  - A fresh agent given only template-py's AGENTS.md rule, the `fanout` skill and the CLI help writes a valid manifest for a real project.
- **Status:** done (trips' manifest lists its 7 open FRs in 4 groups, all started; the live eval is green on it. Its groups all write cli.py and records.py, so they land in depends order)
- **PR:** https://github.com/djdk-inc/development/pull/28
- **Eval:** `fanout/tests/test_manifest.py` (cases `fanout/cases.toml`, check `manifest`; the live check on a temp repo)
- **Live eval:** `fanout/live.py` over the manifests in /mnt/project-files/fanout and their repos' origin/main (read-only)
- **Source:** David, 2026-12-13: "What can we do to structurally fix these and backport them into development / default environment / template-py"

### FR-28: A shared device runs one job at a time

- **Outcome:** two jobs never drive Chrome on the Mac, the Pixel or the Mac's screen at once, a crashed or expired holder never blocks the next one, and plain compute is never queued.
- **Group:** fan-out
- **Workflow:** W2: Device lease
- **Substrate:** mac (the shared devices are on David's Mac; the store is a lock directory there)
- **Owner inputs:** 4
- **Why:** David, 2026-12-13: "the Mac is a single machine so we need to do the queue usage of it so we dont clobber it … queue in terms of using thing like browsers, pixel phone, etc - everything else that we can treat as a fungible compute resource doesn't need queueing."
- **Acceptance:**
  - Of 16 processes racing for one device exactly one gets it, and of 8 threads released at one instant exactly one in each of 30 rounds (red without the lock).
  - Only the holder renews or releases; an expired lease frees the device for the next holder. A killed `lease run` keeps the device while its command still runs, past its ttl, and frees it the moment the command is gone; an interrupted run stops its whole command.
  - A name outside `lease/devices.toml` is refused with exit 2.
- **Status:** open (built, 3 clean room rounds passed; a first run on the Mac's real Chrome and Pixel is next)
- **PR:** https://github.com/djdk-inc/development/pull/28
- **Eval:** `lease/tests/test_lease.py` (cases `lease/cases.toml`)
- **Live eval:** none yet
- **Source:** David, voice call, 2026-12-13 (above)

### FR-29: Mac work reaches the Mac without anyone messaging a Mac session

- **Outcome:** a cloud session or the coordinator gets a Chrome, Pixel, Mac app or Mac compute step done by committing a job file to its own branch; a root worker on the Mac runs it and answers on the job's commit, and no permission card ever appears in Duet for it; a job file cannot widen what the worker may run, read or reach.
- **Group:** fan-out
- **Workflow:** W2: Mac queue
- **Substrate:** mac (the worker runs on David's Mac, started at login by launchd)
- **Owner inputs:** 4
- **Why:** David, 2026-12-13: "Theres also these constant requests for permissions for duet to communicate to claude, that's really breaking autonomous workflows and quite annoying." Every coordinator-to-Mac message raised a card.
- **Acceptance:**
  - A job enqueued from a branch runs once, its answer reaches the requester, and a second sweep does not run it again; two workers run each of three jobs exactly once, also when both claim in the same second.
  - A job whose branch adds its own `macjobs.toml` entry, names another repo or branch, names an entry or device main does not allow, or asks for a prompt where main allows none is refused and runs nothing.
  - A job never sees an environment variable outside the worker's base set and `pass_env`; a paused repo is never cloned.
  - Two worker processes never drive one device at once, take turns on a shared clone, and a commit that adds two job files is refused whole.
  - A job waits while another holder has its device, and runs once the device is free.
  - A job past its timeout is stopped with exit 124; a job left running by a worker that died is answered `lost` once its device is free, so the requester can enqueue it again.
- **Status:** open (built, 3 clean room rounds passed; waits on owner input 4, then a first real job)
- **PR:** https://github.com/djdk-inc/development/pull/28
- **Eval:** `macjob/tests/test_macjob.py` (cases `macjob/cases.toml`)
- **Live eval:** none yet
- **Source:** David, 2026-12-13 (above)

### FR-31: A queued branch lands without a live Claude process

- **Outcome:** a branch in the landing queue is rebased, live-evaled, pushed, opened as a PR and landed by a launchd agent, not a background job of a Claude process, so the queue survives a Claude exit, a restart and a sleeping session; a device that is not ready is reported once within 60 seconds, and a branch that fails is marked FAILED with its log while the queue moves on.
- **Workflow:** W3: landq
- **Substrate:** mac (launchd, the signed-in `gh` and ssh, and the live-eval device are on David's Mac)
- **Owner inputs:** none
- **Why:** in groceries a queue ran as a background job of a Claude process; it died with the process and two finished FRs sat unlanded about 9 hours. The Pixel also dropped off USB and the queue waited silently for hours.
- **Acceptance:**
  - A queue file gives one entry per branch and ignores comments and blank lines (`test_a_queue_file_gives_one_entry_per_branch_and_ignores_comments_and_blanks`).
  - A branch whose every changed path matches `skip_live` lands with no live eval and `Live eval: skipped (docs/text/skills/evals only)` in its PR; any other path runs the eval, pushes with SSH keepalive (never a force push; a branch already on origin is not rebased, land stacks it), and records `Live eval: PASS` (`test_a_branch_changing_only_docs_lands_without_a_live_eval`, `test_a_branch_changing_any_code_path_runs_its_live_eval_and_records_it_in_the_pr`).
  - A branch already on origin/main is skipped and nothing runs for it (`test_a_branch_already_on_origin_main_is_skipped_and_nothing_runs`).
  - A device that is not ready is written once to STATUS, the log, stderr and one notification, then polled quietly, and the branch resumes when it is ready (`test_a_device_that_is_not_ready_is_reported_once_then_polled_quietly_and_the_branch_resumes`).
  - A device that drops during a live eval gets the eval retried, and after 3 tries the branch is FAILED with the log path (`test_a_device_that_drops_during_the_eval_gets_the_eval_retried_and_the_branch_lands`, `test_a_device_that_drops_in_all_three_tries_fails_the_branch_with_its_log_path`).
  - A branch whose land fails is marked FAILED and the queue lands the next branch (`test_a_branch_whose_land_fails_is_marked_failed_and_the_queue_lands_the_next_branch`).
  - The launchd agent is `inc.djdk.landq.<repo>` with RunAtLoad, KeepAlive on crash only, and `~/.local/bin` and `/opt/homebrew/bin` on PATH (`test_the_plist_runs_at_load_and_restarts_only_after_a_crash_with_the_tools_on_path`).
- **Status:** building
- **PR:** none yet
- **Eval:** `landq/tests/test_landq.py`
- **Live eval:** none yet
- **Source:** David, 2026-12-15: "Run the landing queue under launchd (or similar), not as a background job of this Claude process, so it survives restarts. Have it log loudly when adb loses the device." and 2026-12-16: make device waits fail fast and report once

### FR-32: A flagged package is fixed by the tooling

- **Outcome:** when a lock holds a package with an advisory, the owner and the session end up with a tree on a fixed stable version, or without the package and with the removal recorded for the owner, and nobody was asked to decide anything.
- **Workflow:** change a dependency
- **Substrate:** cloud
- **Owner inputs:** none
- **Why:** David, 2026-12-22 (voice): "every single time this happens, that means the rule failed. That means the automation failed." and, the same evening: "a path that is built into the system seamlessly, so that the system chooses the correct path by default... it has to be seamless, it has to be built in, it has to be thoughtless."
- **Acceptance:**
  - A flagged package moves to a fixed stable version, overriding a parent's pin, and the fix is committed (`test_a_flagged_package_moves_to_the_fixed_version_overriding_its_parents_pin`, `test_a_direct_exact_pin_is_rewritten_within_its_major_without_an_override`).
  - With no fix, the direct dependency that pulls it in is removed and `security-escalations.toml` records it (`test_with_no_fix_the_tool_that_pulls_it_in_is_removed_and_escalated`).
  - While the gate or the code still names a removed tool the run stays red (`test_removing_a_tool_the_gate_needs_stays_red_until_a_replacement_exists`).
  - `land` commits the fix with the landing, and lands nothing while a flagged package is unresolved (`test_a_fix_for_a_flagged_package_lands_with_the_branch`, `test_an_unresolved_flagged_package_lands_nothing_and_keeps_its_escalation`).
  - No argument or setting accepts or ignores an advisory (`test_there_is_no_argument_that_accepts_an_advisory`).
- **Status:** open (built and landed through `land`, with no PR)
- **PR:** none yet
- **Eval:** `remedy/tests/test_remedy.py`, `land/tests/test_land.py`
- **Live eval:** none yet
- **Source:** David, 2026-12-22 (above)
