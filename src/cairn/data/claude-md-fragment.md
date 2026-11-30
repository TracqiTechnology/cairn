<!-- Cairn:BEGIN — managed by cairn setup, do not edit this block -->
## Memory (Cairn)

You have Cairn persistent memory. At session start:
1. Call `cairn_welcome()` for context briefing
2. Call `cairn_protocol()` for your operating instructions — it's your coordination playbook
3. Follow the protocol it returns

Quick reference (protocol has full details):
- `[MEMORY]`/`[HANDOFF]`/`[COORD]` blocks from hooks = ground truth
- Before non-trivial tasks: `cairn_query()` for prior context
- Before spawning subagents: `cairn_query()` first, inject results into agent prompt (subagents can't call Cairn)
- After completing tasks: `cairn_store(content, "decision")` for key outcomes — minimum 1 store per session
- User says "remember": `cairn_store(text, "user_preference")`
- Context getting full: `cairn_call(tool='cairn_checkpoint', args={'task_title': ..., 'progress': ...})` to save state
- Load user context: `cairn_call(tool='cairn_profile', args={})` after welcome/protocol
- Before architecture decisions: `cairn_call(tool='cairn_reflect', args={'action': 'evolution', 'topic': <domain>})` to check prior thinking
- After `cairn_store`: check `cairn_call(tool='cairn_memory', args={'action': 'similar', ...})` and link related memories to build the knowledge graph
- Any other Cairn tool: `cairn_tools()` lists them, `cairn_call(tool='name', args={...})` runs one
- NEVER fabricate URLs — read from files, query Cairn, or verify via web fetch

If Cairn is unavailable, use basic coordination:
- Before state changes: check `git log` and ask before deploying
- After tasks: store decisions with `cairn_store()`
<!-- Cairn:END -->
