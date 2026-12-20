# ADR 019: Folder libraries for people without Git

Status: Proposed

## Context

Team libraries are Git repositories (ADR 005, ADR 009). Getting an asset from a
library already works from any folder: a source bound to a plain folder links its
assets like a checkout. Everything that records a change does not: sharing is
blocked with "Library … is not a Git repository, so it cannot record a share", and
`outdated` reports `unknown` because "the library is not a Git checkout here".

Managers, product owners and other business roles use the same agent skills as
developers but do not use Git. Their teams already share files through a synced
cloud folder (OneDrive, a SharePoint library, Google Drive, Dropbox) or a network
drive. Today they can receive a skill from such a folder but cannot pass one on,
see what changed, or review a colleague's proposal.

## Decision

A library can be a **folder library**: a shared folder with a small record kept by
Captain Share instead of Git history. Git libraries are unchanged. The same plans,
previews, ownership checks, locks, archives and share safety checks apply to both;
only the step that records a change differs.

### Recognising a folder library

A folder is a folder library when its root contains `.captain-library/library.json`:

```json
{
  "version": 1,
  "kind": "folder",
  "name": "<library-name>",
  "layout": "flat",
  "maintainers": ["<maintainer-id>"],
  "web_url": "<optional link to the folder in the browser>"
}
```

`captain-share library create PATH --name NAME` writes it after a preview; the
window offers the same as **Create shared folder library**. A folder without this
file is never treated as a library that can record changes, so pointing a source at
an arbitrary folder stays read-only, as today. The file is portable (it lives in the
shared folder); the binding in `sharing.local.json` stays machine-local as before.

### Folder layout

```
<synced-root>/<team-workspace>/            # e.g. the team's shared OneDrive or SharePoint folder
  AGENTS.md                                # workspace guide: where things go, rules for agents
  CLAUDE.md                                # one line: @AGENTS.md
  ACCESS.md                                # who may do what
  memory/                                  # short facts every agent loads
    COMPANY.md
    DECISIONS.md
    people/<person>.md
  docs/                                    # plans, specs, research
  meetings/                                # meeting notes; inbox/ for transcripts
  clients/<client>/                        # client work, optionally with its own AGENTS.md
  agents/
    jobs/                                  # job definitions for a scheduled agent
    library/                               # ← the folder library
      skills/<skill-name>/SKILL.md
      agents/<agent-name>.md
      prompts/<prompt-name>.md
      steering/<steering-name>.md
      profiles/starter.manifest
      .captain-library/
        library.json                       # marks the folder as a library (above)
        records/<kind>/<name>.json         # one record per asset (below)
        versions/<kind>/<name>/v<N>/       # earlier versions, never deleted
        proposed/<kind>/<name>/<proposal-id>/
          proposal.json                    # who, when, note, base version
          <asset files>
        locks/                             # short-lived write locks
```

The library can sit anywhere; inside a shared team workspace as above is the
common case. `.captain-library/` is never linked into agent folders, so agents see
only the assets.

### The asset record

`records/<kind>/<name>.json` replaces Git history for one asset:

```json
{
  "version": 3,
  "hash": "<content snapshot digest>",
  "owner": "<person-id>",
  "history": [
    {"version": 3, "hash": "…", "by": "<person-id>", "at": "2026-…", "note": "…", "from": "direct|proposal"}
  ]
}
```

`<person-id>` is the user's display identity from global settings (`identity.name`,
`identity.email`), asked for once at first setup; without Git there is no other
source. It is a label, not authentication: who can write is decided by the folder's
own permissions. "Shared by / when" and the versions view read this record.

### Sharing (direct)

Allowed for the asset's owner and the library's maintainers; a new asset gets the
sharer as owner. The plan:

1. Runs the existing share checks (hidden characters, credentials, personal paths),
   then the library check command if one is set on this machine (ADR 009).
2. Takes `locks/<kind>-<name>.lock` (user, time; a lock older than ten minutes may
   be taken over, after a warning).
3. Refuses when the library copy no longer matches its record's hash (someone else
   changed it, or sync has not finished) or when sync conflict copies of the asset
   exist (`<name>-<computer>…`); both are shown as conflicts with the paths.
4. Copies the new content into `.captain-library/incoming/<id>/`, moves the current
   version to `versions/<kind>/<name>/v<N>/`, moves the new content into place, and
   writes the record last. A failure before the record is written is rolled back
   from `versions/`.
5. Returns a line to paste into chat: library, asset, version, note and, when
   `web_url` is set, the link.

Adopting the library version after a share works as in ADR 005.

### Proposing (review mode)

Anyone else's share becomes a proposal: the asset is copied to
`proposed/<kind>/<name>/<proposal-id>/` with `proposal.json` (who, when, note, the
version it started from). The library home shows open proposals to the owner and
maintainers, with a diff against the current version. **Approve** runs the direct
share from the proposal (`"from": "proposal"` in the history); **Decline** moves the
proposal to `versions/…/declined/`. Nothing is deleted.

### Updates and outdated

Installed assets are links into the synced folder, so new versions arrive through
the sync client; there is nothing to fetch or pull. "Updated" compares each record's
version with the one remembered in `seen.json`. `outdated` compares an installed
copy (Windows copies, ADR 018) with the record's hash and reports `behind` or
`differs` instead of `unknown`. When the sync client keeps files online-only
(placeholders), the status says so and names the setting to keep the folder on the
device.

### Module boundaries

`folders.py` holds folder-library operations with the same result shapes as the Git
operations in `repositories.py` (share plan and apply, propose, approve, decline,
versions, outdated rows). It uses `config` and `engine` only. Callers choose by
library kind through one helper; CLI and web stay thin (ADR 001).
`scripts/check_repository.py` gets the new module's allowed imports.

## Not in scope

- Concurrent edits are not merged. One owner per asset and the hash check stop a
  silent overwrite; they do not combine two changes.
- No access control beyond the folder's own permissions; the owner field is a label.
- No cloud API backend. A later backend (for example Microsoft Graph for a
  SharePoint library without a synced folder) can implement the same `folders.py`
  operations against a remote store.

## Consequences

People without Git can share, review and update skills in a folder their team
already uses, with the same previews and archives as Git libraries. Sync clients do
not move several files atomically, so another computer can briefly see a version
whose record lags behind; the hash check reports this instead of acting on it.
History lives in the folder and grows with every version; maintainers can archive
old versions by hand. `PRODUCT.md` users widen from developers to every role that
uses agent skills.

## Delivery

1. `library.json`, records, direct share and versions view (CLI and window).
2. Proposals with approve and decline.
3. `outdated`, "Updated" marks and sync-placeholder warnings for folder libraries.
4. Promote from the personal library and starter-set edits into a folder library.
