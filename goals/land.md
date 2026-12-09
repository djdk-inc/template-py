# Goal: landed

**Outcome.** This session's branch is on the trunk (the branch the remote's `HEAD` names), passed the gate, and no branch or worktree of it is left behind.

**Test.** `uv run --frozen python goals/test_land.py [branch]` reads real git state through pygit2 (libgit2). `observe()` returns the facts as values, read through pygit2 objects: shas for the tip, the local branch, the pushed branch and the trunk; worktree paths and the dirty ones; and two booleans, `gated` and `on_trunk`. The trunk and its remote come from the remote's `HEAD` (`refs/remotes/<remote>/HEAD`), never a hardcoded `origin` or `main`. `Landing.state` turns those facts into one `State`, and that state is the exit code. The printed line is for the reader; the tests assert on values and exit codes, never on the line. The test reads local refs and makes no network call: `land` and `git push` keep them current. With no argument it checks the current branch. After the worktree is gone, run it from the main checkout and name the branch.

| Exit | State | The facts | Next action |
|---|---|---|---|
| 0 | `LANDED` | `on_trunk`, `gated`, no worktree, local or pushed branch | none |
| 1 | `NO_TRUNK` | no remote `HEAD` names a trunk | `git remote set-head <remote> --auto` |
| 2 | `NO_BRANCH` | no local branch, no remote branch, no gate record naming it | commit, push |
| 3 | `UNCOMMITTED` | `dirty` lists a worktree | commit |
| 4 | `GATE_RED` | not `on_trunk`; the tip has no record in `<git common dir>/land/gate/` | `git push -u origin HEAD`, fix what the gate reports |
| 5 | `NOT_PUSHED` | gated, but the pushed branch ≠ tip | push |
| 6 | `NOT_LANDED` | gated and pushed, not `on_trunk` | `land <branch>` |
| 7 | `UNGATED` | `on_trunk` with no gate record | say how the trunk moved |
| 8 | `LEFT_BEHIND` | `on_trunk`, gated, but a worktree, local branch or pushed branch remains | the printed cleanup commands |
| 64 | usage | on the trunk or detached with no branch named | name the branch |

The test counts the branch as on origin/main when every commit has a patch-equivalent there (patch ids, like `git cherry`). It also counts it when merging the branch into main would change nothing (an in-memory merge), so cherry-picks and squashes both count. pre-push writes each gate record as `<time> <branch>`, the branch name on the remote. That record is how the test finds the branch's tip after the branch is deleted.

**/goal.** Paste this to start a session on it, or to finish one:

```
/goal `uv run --frozen python goals/test_land.py <this session's branch>` exits 0. Get there yourself: commit, `git push -u origin HEAD`, `land <branch>`, then remove the branch's worktree and branches. Each FAIL line names the next action. Run every action yourself, and ask only when you need access you don't have.

A headless session takes the same line: `claude -p "<the /goal line>" --permission-mode auto`.
```

**Hooks.** These enforce the outcome. Neither one runs the test.

- pre-push (git) is the gate. It reads the trunk from the remote's `HEAD` and refuses a push to it from anywhere except land's scratch tree, so the trunk moves only through `land`. With no remote `HEAD` it refuses every push before running the gate. The gate record it writes names the branch.
- Stop (Claude) runs plain shell and git. If the session stands on a branch other than the trunk (read from the remote's `HEAD`), in a tree that has `goals/test_land.py`, the branch still exists, so the outcome cannot hold. The hook nudges Claude once toward the test. When `stop_hook_active` is set it lets the stop through.

**Acceptance.** PRODUCT.md's FR "Work is merged and landed" lists the acceptance lines; `goals/test_land_acceptance.py` has one test per line, named by it. Releases go through `land` too: `scripts/release.py` lands `release/vX.Y.Z`, then tags the landed commit.
