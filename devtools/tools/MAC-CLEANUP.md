# mac-cleanup

`tools/mac-cleanup.sh` frees disk on the Mac. Dry run by default.

```bash
bash tools/mac-cleanup.sh           # list what it would delete
bash tools/mac-cleanup.sh --apply   # delete it
```

It removes regenerable caches, scratchpads untouched for 3+ days, and linked
worktrees under `~/workspace` that are clean, merged or on a remote, and
untouched for 2 days. It never removes a main checkout, a dirty tree, or a
tree under `/private/tmp`. Run it by hand about monthly; there is no
scheduled job on the Mac.

## Landing this change

```bash
cd ~/workspace/Development && land prepare/go-ahead
```

`prepare/go-ahead` is `work/mac-cleanup` plus this note, so landing it brings
in the script, its tests and this file together.
