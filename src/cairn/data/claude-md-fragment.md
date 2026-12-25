<!-- Cairn:BEGIN — managed by cairn setup, do not edit this block -->
## Memory (Cairn)

Cairn is a memory store shared by every agent session on this machine. Hooks add relevant memories to your context as `[MEMORY_CONTEXT]` blocks: notes from earlier sessions. Check them against the code before relying on them.

Reading:
- Before non-trivial work an earlier session may have touched, call `cairn_query(query=...)`. Results are one-line summaries with ids.
- Full text of a result: `cairn_query(ids=['mem-...'])`.
- Subagents can't reach Cairn: query first and put what matters in their prompt.

Durable knowledge for a repo belongs in the repo, where every session reads it: use the `cairn-lessons` skill to propose short edits to its CLAUDE.md, docs or LESSONS.md. `cairn_store` is for what has no repo to live in.

Storing, with `cairn_store(content, event_type, summary=..., paths=[...])`:
- Store why, not how: the repo, git history and PRs carry how. That is why something was done, why it was done that way and what was rejected (`decision`); lessons learned on the way, as symptom, cause and fix (`error_pattern`, `lesson_learned`); contracts between repos or services; environment facts; and user preferences when the user says "remember" (`user_preference`).
- Don't store what shipped, what you did, or anything `git log` answers.
- `summary`: one line of at most 280 characters that stands on its own: the rule or claim, not the story. It is all a later agent sees until it asks for more.
- `paths`: the repo-relative files the memory is about.

Other Cairn tools: `cairn_tools()` lists them and `cairn_call(tool='name', args={...})` runs one.
<!-- Cairn:END -->
