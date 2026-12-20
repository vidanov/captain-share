# ADR 020: Install and update without Git or a terminal

Status: Proposed

## Context

Installing Captain Share needs Python, Git, pipx and a terminal
(`pipx install git+https://…`), and updating uses the same tools (ADR 015). That
fits developers. Managers and other business roles who share skills through a
folder library (ADR 019) have none of these, often no admin rights, and use
company-managed laptops where unsigned apps and scripts are blocked or warned about.

## Decision

Captain Share gets a **per-user release install**: a wheel and a small installer
per operating system, needing no Git, no terminal and no admin rights. Git and pip
installs stay as they are.

### Release files

Each release publishes, on GitHub Releases and optionally in a team folder:

- `captain_share-<version>-py3-none-any.whl`
- `release.json`:

  ```json
  {
    "version": 1,
    "release": "<version>",
    "wheel": "captain_share-<version>-py3-none-any.whl",
    "sha256": "<wheel digest>",
    "python": {"min": "3.9", "standalone": {"<platform>": {"url": "…", "sha256": "…"}}},
    "notes": "<changelog entry>"
  }
  ```

- `Install Captain Share.command` (macOS) and `Install Captain Share.cmd` (Windows),
  the same for every release; they read `release.json` beside them.

Release files are signed with Sigstore in CI; the installer and the updater verify
the wheel's hash from `release.json` in every case, and the signature when the
release came from GitHub. A release copied into a team folder is trusted through
that folder's permissions, like any file the team shares there.

### Installer

The installer, double-clicked from a download or from the team folder:

1. Uses a system Python 3.9+ if one is found; otherwise downloads the standalone
   Python named in `release.json` for this platform and checks its hash. Nothing
   else is downloaded, and nothing is piped into a shell.
2. Creates a private environment in the user's application folder
   (`~/Library/Application Support/Captain Share`, `%LOCALAPPDATA%\Captain Share`)
   and installs the wheel into it after checking its hash.
3. Writes `install.json` there: kind `release`, version, and where releases come
   from (`github` or the folder path), so updates use the same channel.
4. Creates a launcher that runs `captain-share serve --open`: an app in
   `~/Applications` built with `osacompile` (macOS), a Start menu shortcut
   (Windows). It adds the command to the user's PATH only when asked.
5. Opens the window.

Running the installer again repairs or upgrades the same installation; it never
touches a Git or pip install of Captain Share on the same machine.

### Updates (extends ADR 015)

`selfupdate.installation()` recognises kind `release` from `install.json`. Update
reads `release.json` from the recorded channel, shows version and notes, then
installs the newer wheel into the same environment after the hash check (and
signature check for GitHub). It never downgrades and keeps the previous wheel so
**Undo update** can return to it. **Restart window** works as today.

### First run for people without Git

When no library is connected and Git is not available, the first-run screen offers:

1. **Choose the team folder**: a synced folder that is, or becomes, a folder
   library (ADR 019), with a hint to keep it on this device.
2. **Choose your agents** (ADR 005).
3. **Install the captain-share skill** for those agents (ADR 017).

Git-only actions (clone by address, push, review branches) are hidden while no Git
library is connected; they appear once one is.

### Platform trust

- macOS: the installer script and launcher are not notarised in this step; the
  first start needs "Open" from the context menu once, and the README says so.
- Windows: SmartScreen may warn once for the `.cmd`.
- A signed and notarised app (Apple Developer ID, a Windows code-signing
  certificate) and `.pkg`/`.msi` packages for IT rollout (Intune, Jamf) are a
  later step with the same payload; they need certificates the project does not
  hold yet.

## Consequences

People without Git or a terminal can install, update and start Captain Share and
work with a folder library. The project publishes wheels, `release.json` and
signatures for each release, and the release workflow gains a build and signing
job. A standalone Python download makes the first install larger (tens of MB) and
needs network access to its host unless a team folder carries it. Companies that
block unsigned scripts still need the signed app or an IT package.

## Delivery

1. Release workflow: wheel, `release.json`, Sigstore signatures.
2. Installer scripts for macOS and Windows; launcher; `install.json`.
3. `release` kind in `selfupdate.py`, update and undo from GitHub or a team folder.
4. First-run path without Git.
5. Later: signed app and IT packages.
