---
name: fanout
description: Use at a project's kickoff, whenever work splits, when a step needs Chrome on the Mac, the Pixel or the Mac's screen, or when a cloud session needs anything run on the Mac. Writes the fan-out manifest the coordinator starts sessions from, takes device leases, and queues Mac jobs instead of messaging a Mac session (development directives 41, 42, 43).
---

# Fan out, lease devices, queue Mac work

The tools come from djdk-inc/development: `uv tool install git+https://github.com/djdk-inc/development` puts
`fanout`, `lease` and `macjob` on PATH. Each prints its full usage with `--help`.

## 1. The fan-out manifest (directive 41)

At kickoff, and whenever you split work, list every independent FR group so each runs in its own cloud session.

1. Read `PRODUCT.md`. Group FRs that depend on each other or share code and context; every other set is its own
   group. Prefer more, smaller groups: sessions are cheap, waiting is not.
2. `fanout manifest new <owner>/<repo> --lead "<your session's name>" > /tmp/<repo>.json` and fill one group each:
   - `id` a slug; `title` the outcome; `branch` its own (never the base); `frs` like `FR7` (no leading zeros);
   - `touches` the path globs it writes; two groups that write the same paths must be ordered with `depends`;
   - `substrate`: `cloud` unless a step needs the Mac (`mac`) or a shared device (`device`, with `devices` from
     `chrome`, `pixel`, `mac-screen`);
   - `dk_inputs`: what only the owner can give (a sign-in, a share, a consent), or `[]`;
   - `state`: `lead` for the one group you keep working, `open` for the rest; `session` null.
3. `fanout manifest validate /tmp/<repo>.json` until it prints `valid`, then copy it to
   `/mnt/project-files/fanout/<repo>.json` (create the folder if missing). Re-read the file just before changing
   it later; to change one group's state use `fanout manifest mark`.
4. Keep working your `lead` group. Do not start or message other sessions: the coordinator runs
   `fanout manifest pending` and starts one session per listed group.

## 2. Device leases (directive 42)

Before driving a shared device, hold its lease for the whole step:

```sh
lease run pixel --holder "<session or worker name>" --purpose "cart check" --wait 600 -- <command>
```

`lease status` shows who holds what. Never lease compute: anything not in `lease/devices.toml` runs at once.

## 3. Mac jobs from the cloud (directive 43)

Never message a Mac session to run something. Instead, from your own branch in the repo:

```sh
macjob enqueue --device pixel --entry cart-check --requested-by "<your session's name>" -- --dry-run
macjob wait <id>        # exit 0 done and green, 1 red or refused, 3 still waiting
```

The command must be an entry in this repo's `macjobs.toml` on main, which names the devices it may use:

```toml
[entry.cart-check]
command = ["uv", "run", "--frozen", "python", "-m", "app", "cart", "check"]
devices = ["pixel"]
```

Adding an entry is a normal change that lands through the gate; a job's own branch cannot add one. Prompt jobs
(`--prompt`) run only where main's `macjobs.toml` has `[prompt] devices = [...]`.
