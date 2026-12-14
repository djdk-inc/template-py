---
name: fanout
description: Use at a project's kickoff, whenever work splits, when a step needs Chrome on the Mac, the Pixel or the Mac's screen, or when a cloud session needs anything run on the Mac. Writes the fan-out manifest the coordinator starts sessions from, takes device leases, and queues Mac jobs instead of messaging a Mac session (development directives 41, 42, 43).
---

# Fan out, lease devices, queue Mac work

The tools come from template-py's `devtools/`: `uv tool install "git+https://github.com/djdk-inc/template-py@31d049c0b593d65a7ad84374750971a1ccf00a09#subdirectory=devtools"` puts
`fanout`, `lease` and `macjob` on PATH. Each prints its full usage with `--help`.

## 1. The fan-out manifest (directive 41)

At kickoff, and whenever you split work, list every FR so each runs in its own cloud session: one FR, one branch,
one session (directive 44).

1. Read the project's FRs (`PRODUCT/`, and `PRODUCT.md` for older ones). Each FR is one manifest entry; an FR that
   depends on another names it in `depends` and starts once it lands. Sessions are cheap, waiting is not.
2. `fanout manifest new <owner>/<repo> --lead "<your session's name>" > /tmp/<repo>.json` and fill one entry per FR:
   - `id` a slug; `title` the outcome; `branch` the branch its session will push (never the base); `frs` the
     one FR, like `FR7` (no leading zeros);
   - `touches` the code, test, config and data globs it writes; two entries that write the same paths must be
     ordered with `depends`. Leave out the documents every FR edits (PRODUCT.md, HISTORY.md, AGENTS.md,
     README.md, CLAUDE.md): the validator ignores them, and listing them would chain every entry;
   - `substrate` is where the entry's own session runs: `cloud`, also when a few steps need the Mac or a device
     (those go to the Mac queue, section 3); `mac` when the session must run on the Mac throughout; `device`
     when the session itself drives a shared device throughout, with `devices` from `chrome`, `pixel`,
     `mac-screen`;
   - `dk_inputs`: everything only the owner can give (a sign-in, a share, a consent, a device, an export, a
     decision, an environment secret or setting), or `[]`;
   - `state`: `lead` for the one entry you keep working, `open` for the rest; `session` null.
3. `fanout manifest validate /tmp/<repo>.json` until it prints `valid`, then copy it to
   `/mnt/project-files/fanout/<repo>.json` (create the folder if missing). Re-read the file just before changing
   it later; to change one entry's state use `fanout manifest mark` (it refreshes `updated`; set `updated`
   yourself when you edit by hand).
4. Keep working your `lead` entry. Do not start or message other sessions: the coordinator runs
   `fanout manifest pending` (one JSON object per startable entry, with the manifest's path) and starts one
   session per listed entry. `fanout manifest --help` has the full schema.

## 2. Device leases (directive 42)

Before driving a shared device, hold its lease for the whole step:

```sh
lease run pixel --holder "<session or worker name>" --purpose "cart check" --wait 600 -- <command>
```

`lease status` shows who holds what. Never lease compute: anything not in `lease/devices.toml` runs at once.
While the command runs the device stays held, even if `lease run` itself dies; kill the command to free it.

## 3. Mac jobs from the cloud (directive 43)

Never message a Mac session to run something. Instead, from your own branch in the repo:

```sh
macjob enqueue --device pixel --entry cart-check --requested-by "<your session's name>" -- --dry-run
macjob wait <id>        # exit 0 done and green, 1 red, refused or lost (enqueue again), 2 no such job on this branch, 3 still waiting
```

The command must be an entry in this repo's `macjobs.toml` on main, which names the devices it may use:

```toml
[entry.cart-check]
command = ["uv", "run", "--locked", "python", "-m", "app", "cart", "check"]
devices = ["pixel"]
```

Adding an entry is a normal change that lands through the gate; a job's own branch cannot add one. Prompt jobs
(`--prompt`) run only where main's `macjobs.toml` has `[prompt] devices = [...]`. The job sees `MACJOB_ID`,
`MACJOB_DEVICE` and `MACJOB_REPO` and a minimal environment; worker config and limits are in
`macjob worker --help`.
