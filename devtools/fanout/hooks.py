"""fanout's hooks (directive 29): `fanout hook stop|guard|land`, wired like `autonomy hook`.

stop   Claude Code Stop hook for the frontend session. Blocks the turn while main's ready set is non-empty,
       naming `fanout`; passes when it is empty. A fanned-out session (on a `work/fr-*` branch) executes and
       returns (directive 22), so it is never asked to fan out. Like `autonomy hook stop`, a turn already
       continued by a Stop hook (`stop_hook_active`) passes, so a start that keeps failing cannot trap the
       session; the failure is in fanout's own report.
guard  Claude Code PreToolUse hook on edit tools (Edit, Write, MultiEdit, NotebookEdit). In a `work/fr-NNN-*`
       worktree it denies an edit outside FR-NNN's `Touches:` on main, naming the FR and its globs; an FR main
       has no `Touches:` for denies everything. Edits outside such worktrees pass untouched.
       Named gap: shell writes (Bash `>`, `sed -i`, `git apply`, scripts) do not pass through edit tools, and
       this guard does not see them. `land` still ejects a branch whose commits conflict with another's.
land   Run by `land` after every successful landing: fetch, plan, start the ready FRs. Always exits 0: a
       fanout failure is reported, and the landing it follows stands.

Settings (in a repo's .claude/settings.json):
  "Stop":       [{"hooks": [{"type": "command", "command": "fanout hook stop"}]}]
  "PreToolUse": [{"matcher": "Edit|Write|MultiEdit|NotebookEdit",
                  "hooks": [{"type": "command", "command": "fanout hook guard"}]}]
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TextIO, cast

from fanout.plan import WORK_BRANCH, matches
from fanout.product import fr_id
from fanout.repo import Repo, current_branch, git

Json = dict[str, Any]


def stop_reason(payload: Json) -> str | None:
    if payload.get("stop_hook_active"):
        return None
    cwd = Path(str(payload.get("cwd") or Path.cwd()))
    repo = Repo.find(cwd) if cwd.is_dir() else None
    if repo is None or WORK_BRANCH.match(current_branch(cwd)):
        return None
    plan = repo.plan()
    if not plan.ready:
        return None
    names = ", ".join(f"{fr.id} ({fr.title})" for fr in plan.ready)
    return (
        f"{len(plan.ready)} FR(s) are ready and not started: {names}. Run `fanout` now to start one session per "
        "ready FR (directive 29); `fanout --dry-run` prints the plan. Starting them is not optional."
    )


def _existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path if path.is_dir() else path.parent


def guard_reason(payload: Json) -> str | None:
    tool_input = cast(Json, payload.get("tool_input") or {})
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not raw:
        return None
    path = Path(str(raw))
    if not path.is_absolute():
        path = Path(str(payload.get("cwd") or Path.cwd())) / path
    path = path.resolve()
    where = _existing(path)
    branch = current_branch(where)
    work = WORK_BRANCH.match(branch)
    if work is None:
        return None
    top = Path(git(["rev-parse", "--show-toplevel"], where, check=False)).resolve()
    rel = path.relative_to(top).as_posix() if path.is_relative_to(top) else None
    if rel is None:
        return None
    number = int(work.group(1))
    repo = Repo.find(where)
    fr = next((f for f in repo.frs() if f.number == number), None) if repo else None
    if fr is None or fr.touches is None:
        return (
            f"{fr_id(number)} on main declares no Touches:, so worktree {top} ({branch}) may edit nothing "
            "(directive 29). Add its Touches: to PRODUCT.md on main."
        )
    if any(matches(glob, rel) for glob in fr.touches):
        return None
    return (
        f"{rel} is outside {fr.id}'s Touches: ({', '.join(fr.touches)}). This worktree ({branch}) edits only "
        f"those paths (directive 29). If {fr.id} needs it, its Touches: on main must say so."
    )


def run(event: str, stdin: str, stdout: TextIO) -> int:
    payload = cast(Json, json.loads(stdin or "{}"))
    if event == "stop":
        reason = stop_reason(payload)
        if reason:
            stdout.write(json.dumps({"decision": "block", "reason": reason}))
        return 0
    reason = guard_reason(payload)
    if reason:
        stdout.write(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
    return 0
