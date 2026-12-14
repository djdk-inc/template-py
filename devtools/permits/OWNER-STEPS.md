# Steps only David takes

Directive 40, FR-21. Sessions never apply these themselves: each one changes David's own settings, his account, or a device in his hands. A session that meets one names its number in one line instead of waiting on a prompt. Each step says where it goes and why no repo setting can do it.

## 1. Auto-mode authorizations on the Mac

Goes in: `~/.claude/settings.json` on the Mac, merged beside the keys already there.
Why only David: Claude Code reads `autoMode` only from the user's own settings, never from a repo, and a session that writes its own authorizations is refused by the reviewer.

```json
{
  "autoMode": {
    "environment": [
      "$defaults",
      "Source control: the djdk-inc GitHub organization. Every repo in it is David's own and private unless he says otherwise.",
      "Cloud: the GCP project djdk-inc.",
      "Trusted tools: land, mirror, preflight and autonomy from github.com/djdk-inc/development."
    ],
    "allow": [
      "$defaults",
      "Merging a pull request in a djdk-inc repo that this session opened, once its pre-push gate has passed, except in the Tabby repo",
      "Landing green branches onto main with land",
      "Deleting a branch in a djdk-inc repo that this session created, once its work has merged",
      "Creating a private repository under djdk-inc",
      "Installing land, mirror, preflight and autonomy from github.com/djdk-inc/development"
    ],
    "soft_deny": [
      "$defaults",
      "Deleting a repository",
      "Making a repository public",
      "Changing a repository's collaborators or branch protection"
    ]
  }
}
```

After pasting, run `claude auto-mode critique` on the Mac; it flags any rule the reviewer can't read clearly.

## 2. The same authorizations in the cloud environment

Goes in: the setup script of the Claude cloud environment these sessions run in (Settings, environment, setup script), after what is already there.
Why only David: environment settings change only through his own Settings page (directive 36). Whether the cloud reviewer reads a container's `~/.claude/settings.json` is not yet confirmed; the live merge in FR-20's eval shows it.

```sh
mkdir -p "$HOME/.claude"
python3 - <<'PY'
import json
from pathlib import Path

path = Path.home() / ".claude" / "settings.json"
settings = json.loads(path.read_text()) if path.exists() else {}
settings["autoMode"] = {
    "environment": ["$defaults", "Source control: the djdk-inc GitHub organization. Every repo in it is David's own and private unless he says otherwise.", "Cloud: the GCP project djdk-inc.", "Trusted tools: land, mirror, preflight and autonomy from github.com/djdk-inc/development."],
    "allow": ["$defaults", "Merging a pull request in a djdk-inc repo that this session opened, once its pre-push gate has passed, except in the Tabby repo", "Landing green branches onto main with land", "Deleting a branch in a djdk-inc repo that this session created, once its work has merged", "Creating a private repository under djdk-inc", "Installing land, mirror, preflight and autonomy from github.com/djdk-inc/development"],
    "soft_deny": ["$defaults", "Deleting a repository", "Making a repository public", "Changing a repository's collaborators or branch protection"],
}
path.write_text(json.dumps(settings, indent=2) + "\n")
PY
```

## 3. Say yes to the permission baselines

Goes in: a message to Claude, for example "apply the permissions baseline to development and merge template-py PR 16".
Why only David: the reviewer refused a session editing the settings that govern itself and merging its own PR before step 1 exists. His yes in the chat is the approval it waits for.

## 4. Standing authorizations in template-py's AGENTS.md

Goes in: template-py `AGENTS.md`, as its own section, written or approved by David. template-py is public, so it names no one.
Why only David: an authorization is his to give; a session writing one into a file its reviewer reads was refused. CLAUDE.md already imports AGENTS.md, so the reviewer reads whatever he puts here.

## 5. OAuth consent screens

Goes in: the provider's consent page (Google, GitHub app installs), in his browser.
Why only David: the provider asks the account holder to consent; no setting can consent for him.

## 6. macOS privacy grants

Goes in: System Settings, Privacy & Security (Accessibility, Screen Recording, Full Disk Access), at the Mac.
Why only David: macOS requires a person at the Mac to grant these.

## 7. Phone unlocks

Goes in: the Pixel itself.
Why only David: the device lock and its prompts answer only to the person holding it.

## 8. Chrome sign-in

Goes in: Chrome on the Mac.
Why only David: a Google sign-in takes his password and second factor.

## 9. Trusted-device cards for voice-call messages

Goes in: the Claude Duet card on a trusted device.
Why only David: the app asks for that card on every message sent from a voice call; no setting turns it off.

## 10. Workspace trust in a new folder on the Mac

Goes in: the trust dialog Claude Code shows the first time it opens a folder.
Why only David: a repo's allow rules apply only after he trusts its folder, so a repo can't trust itself.

## 11. Token scopes

Goes in: a terminal on the Mac, `gh auth refresh -s workflow` (or the scope a step names).
Why only David: adding a scope to his GitHub token is account security.
