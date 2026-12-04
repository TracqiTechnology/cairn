---
name: cairn-lessons
description: Turn what a session learned into short, reviewed edits to the repo's own docs (CLAUDE.md, docs/, LESSONS.md). Use when the Stop hook asks for lessons, when the user says "remember this" or "write that down", or after a session that found a gotcha, settled a decision or learned a contract with another repo.
---

# Lessons into the repo

A later agent reliably reads what is in the repo: CLAUDE.md is loaded into every
session, and docs are versioned and reviewed with the code. A memory store has to
be searched, and usually isn't. So durable knowledge goes into the repo, and the
store keeps only what has no repo to live in.

## 1. Decide whether there is anything to write

Keep an item only if a later session in this repo will need it AND cannot get it
from the code, `git log`, the PRs or the docs already in the repo. That means:

- **A gotcha:** symptom, cause and fix, e.g. "Spring test contexts drop a shared
  H2 schema on eviction; give each test DB a random suffix."
- **A contract with another repo or service:** endpoints, field names, units,
  status values, what the other side guarantees.
- **A decision:** what was chosen, the alternative that was rejected, and why.
- **An environment fact:** a device pool, a credential's location, a CI quirk.
- **A rule the user stated:** in their words, with the date.

Leave out what shipped, what you did, file lists, test counts and anything
`git log` answers. If nothing qualifies, say so in one line and stop. Most
sessions have nothing to add.

## 2. Pick the home

| Item | Home |
|---|---|
| Rule or gotcha for this repo | The repo's `CLAUDE.md`, in the section it belongs to (or `AGENTS.md` if that is what the repo uses) |
| Contract with another repo | `docs/contracts/<name>.md` in the repo that consumes it, or the existing contract doc |
| Design decision | The repo's existing decisions or design doc under `docs/`; else a short entry in `CLAUDE.md` |
| A lesson the user keeps across repos | The user's `LESSONS.md` or global rules, if they have one |
| Environment fact with no repo | `cairn_store(content, "constraint", summary=..., paths=[...])` |

Follow the file's existing structure and tone. Edit an existing line rather than
adding a near-duplicate, and correct a line that is now wrong.

## 3. Propose, then apply only what is approved

Show at most three edits as a unified diff, each with one line on why a later
session needs it. Ask the user to approve. Apply only the edits they approve,
then stop. Never commit or push as part of this.

Keep each edit short: one to three lines, stated as the rule, not the story.
