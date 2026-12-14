#!/bin/bash
# Mac disk cleanup. Dry run by default; pass --apply to delete.
# Safe tier only: regenerable caches, merged/pushed clean worktrees, stale scratchpads.
# Never touches: dirty or unpushed worktrees, ~/.cache/huggingface, ~/.colima, medbot_* tmp.
set -u
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1
say() { printf '%s\n' "$*"; }
del() { # path
  [ -e "$1" ] || return 0
  say "  $(du -sh "$1" 2>/dev/null | cut -f1)  $1"
  [ $APPLY = 1 ] && rm -rf "$1"
}

say "== regenerable caches"
for p in ~/.cache/uv ~/.npm/_cacache ~/Library/Caches/trivy ~/Library/Caches/ms-playwright \
         ~/Library/Caches/Stylist/uv ~/Library/Caches/Homebrew "${CLAUDE_TMP:-/private/tmp/claude-501}"/uv \
         "${CLAUDE_TMP:-/private/tmp/claude-501}"/py314; do del "$p"; done

say "== claude scratchpads untouched for 3+ days"
for d in "${CLAUDE_TMP:-/private/tmp/claude-501}"/s/*; do
  [ -d "$d" ] || continue
  [ -z "$(find "$d" -type f -mtime -3 2>/dev/null | head -1)" ] && del "$d"
done

say "== clean worktrees that are merged or on a remote"
for r in ~/workspace/*; do
  [ -d "$r/.git" ] || continue   # main checkouts only: a worktree has a .git file, not a dir
  m=$(git -C "$r" rev-parse --verify -q origin/main || git -C "$r" rev-parse --verify -q origin/master) || continue
  # NR>1 skips the first entry, which is always the main checkout itself
  git -C "$r" worktree list --porcelain | awk '/^worktree /{n++; if (n>1) print $2}' | while read -r p; do
    case "$p" in "$r"|*/.git/land/tree) continue;; esac
    case "$p" in "$HOME"/workspace/*) ;; *) continue;; esac   # only ~/workspace; never /private/tmp trees
    [ -d "$p" ] || continue
    [ -z "$(git -C "$p" status --porcelain)" ] || continue
    # skip trees someone touched in the last 2 days (likely in use)
    [ -z "$(find "$p" \( -name node_modules -o -name .venv -o -name .git \) -prune -o -type f -mtime -2 -print -quit 2>/dev/null)" ] || continue
    h=$(git -C "$p" rev-parse HEAD)
    if git -C "$r" merge-base --is-ancestor "$h" "$m" 2>/dev/null || [ -n "$(git -C "$r" branch -r --contains "$h")" ]; then
      say "  $(du -sh "$p" | cut -f1)  $p"
      [ $APPLY = 1 ] && git -C "$r" worktree remove "$p"
    fi
  done
done

say "== local branches already merged into main, and stale worktree records"
for r in ~/workspace/*; do
  [ -d "$r/.git" ] || continue
  m=$(git -C "$r" rev-parse --verify -q origin/main || git -C "$r" rev-parse --verify -q origin/master) || continue
  [ $APPLY = 1 ] && { git -C "$r" fetch -q --prune origin 2>/dev/null; git -C "$r" worktree prune; }
  # "*" = checked out here, "+" = checked out in another worktree: both are skipped
  git -C "$r" branch --merged "$m" --format='%(HEAD)%(refname:short)' | grep -v -E '^[*+]|^ ?(main|master)$' | sed 's/^ //' | while read -r b; do
    say "  branch  $(basename "$r"): $b"
    [ $APPLY = 1 ] && git -C "$r" branch -d "$b" >/dev/null
  done
done

say "== free space"; df -h /System/Volumes/Data | tail -1
[ $APPLY = 1 ] || say "(dry run: re-run with --apply)"
