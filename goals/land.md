# Goal: landed

**Outcome.** This session's branch is on origin/main, passed the gate, and no branch or worktree of it is left behind.

**Test.** `uv run --frozen python goals/test_land.py [branch]` reads real git state through pygit2 (libgit2). `observe()` returns the facts as values: shas for the tip, local branch, `origin/<branch>` and origin/main; worktree paths and the dirty ones; and two booleans, `gated` and `on_main`. `Landing.state` turns those facts into one `State`, and that state is the exit code. The printed line is for the reader; the tests assert on values and exit codes, never on the line. The test reads local refs and makes no network call: `land` and `git push` keep them current. With no argument it checks the current branch. After the worktree is gone, run it from the main checkout and name the branch.

| Exit | State | The facts | Next action |
|---|---|---|---|
| 0 | `LANDED` | `on_main`, `gated`, no worktree, local or remote branch | none |
| 1 | `NO_MAIN` | no `refs/remotes/origin/main` | `git fetch origin` |
| 2 | `NO_BRANCH` | no local branch, no remote branch, no gate record naming it | commit, push |
| 3 | `UNCOMMITTED` | `dirty` lists a worktree | commit |
| 4 | `GATE_RED` | not `on_main`; the tip has no record in `<git common dir>/land/gate/` | `git push -u origin HEAD`, fix what the gate reports |
| 5 | `NOT_PUSHED` | gated, but `origin/<branch>` ≠ tip | push |
| 6 | `NOT_LANDED` | gated and pushed, not `on_main` | `land <branch>` |
| 7 | `UNGATED` | `on_main` with no gate record | say how main moved |
| 8 | `LEFT_BEHIND` | `on_main`, gated, but a worktree, local branch or `origin/<branch>` remains | the printed cleanup commands |
| 64 | usage | on main or detached with no branch named | name the branch |

The test counts the branch as on origin/main when every commit has a patch-equivalent there (patch ids, like `git cherry`). It also counts it when merging the branch into main would change nothing (an in-memory merge), so cherry-picks and squashes both count. pre-push writes each gate record and names the pushed branch in it. That record is how the test finds the branch's tip after the branch is deleted.

**/goal.** Paste this to start a session on it, or to finish one:

```
/goal `uv run --frozen python goals/test_land.py <this session's branch>` exits 0. Get there yourself: commit, `git push -u origin HEAD`, `land <branch>`, then remove the branch's worktree and branches. Each FAIL line names the next action. Run every action yourself, and ask only when you need access you don't have.
```

**Hooks.** These enforce the outcome. Neither one runs the test.

- pre-push (git) is the gate. It refuses a push to `main` from anywhere except land's scratch tree, so `main` moves only through `land`. The gate record it writes names the branch.
- Stop (Claude) runs plain shell and git. If the session stands on a branch other than main, in a tree that has `goals/test_land.py`, the branch still exists, so the outcome cannot hold. The hook nudges Claude once toward the test. When `stop_hook_active` is set it lets the stop through.
