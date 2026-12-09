# Goal: landed

**Outcome.** This session's branch is on origin/main, passed the gate, and no branch or worktree of it is left behind.

**Test.** `uv run --frozen python goals/test_land.py [branch]` checks real git state through pygit2 (libgit2) and prints one line, `PASS land: …` or `FAIL land: <reason>; next: <action>`. It exits 0 only on PASS. It reads local refs and makes no network call: `land` and `git push` keep them current. With no argument it checks the current branch. After the worktree is gone, run it from the main checkout and name the branch.

| State | What git shows | Next action |
|---|---|---|
| uncommitted | a worktree of the branch has changes | commit them |
| gate red | the tip has no record in `<git common dir>/land/gate/` | `git push -u origin HEAD`, fix what the gate reports |
| not landed | the tip is gated, but its changes are not on origin/main | `land <branch>` |
| left behind | on origin/main, but a worktree, local branch or `origin/<branch>` remains | remove them |
| landed | on origin/main, gated, nothing left | none |

The test counts the branch as on origin/main when every commit has a patch-equivalent there (patch ids, like `git cherry`). It also counts it when merging the branch into main would change nothing (an in-memory merge), so cherry-picks and squashes both count. pre-push writes each gate record and names the pushed branch in it. That record is how the test finds the branch's tip after the branch is deleted.

**/goal.** Paste this to start a session on it, or to finish one:

```
/goal `uv run --frozen python goals/test_land.py <this session's branch>` prints PASS. Get there yourself: commit, `git push -u origin HEAD`, `land <branch>`, then remove the branch's worktree and branches. Each FAIL line names the next action. Run every action yourself, and ask only when you need access you don't have.
```

**Hooks.** These enforce the outcome. Neither one runs the test.

- pre-push (git) is the gate. It refuses a push to `main` from anywhere except land's scratch tree, so `main` moves only through `land`. The gate record it writes names the branch.
- Stop (Claude) runs plain shell and git. If the session stands on a branch other than main, in a tree that has `goals/test_land.py`, the branch still exists, so the outcome cannot hold. The hook nudges Claude once toward the test. When `stop_hook_active` is set it lets the stop through.
