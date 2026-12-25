# MCP Tools Reference

The tools the Cairn MCP server registers. The tool table is `TOOLS` in `src/cairn/server/registry.py`; names, descriptions and parameters below are read from it and from `src/cairn/server/context_tool_schemas.py`, not written by hand.

## Counts

| Group | Count | Where it comes from |
|---|---|---|
| Composite tools | 15 | `TOOL_SCHEMAS` in `registry.py`. Four are standalone; most of the others take an `action`. |
| Meta-tools | 2 | `cairn_tools` and `cairn_call`, used by the condensed tool list. |
| Context tools | 2 | `context_packet` is always advertised. `context_assemble` is advertised only when `CAIRN_CONTEXT_WIRE` is `1`, `true` or `yes`. |
| Callable-only aliases and granular handlers | 23 | Registered handlers with no advertised schema. See [Aliases](#callable-only-aliases-and-granular-handlers). |
| **Registered handlers** | **42** | Every name the server dispatches. |

Plugins installed under the `cairn.plugins` entry-point group can add tools on top of these. None ship with Cairn.

## What a client lists

Condensed mode is the default. Set `CAIRN_CONDENSED=0` to list every advertised schema instead.

| Mode | Tools listed |
|---|---|
| Condensed (default) | `cairn_store`, `cairn_query`, `cairn_welcome`, `cairn_protocol`, `cairn_tools`, `cairn_call` (6 tools) |
| `CAIRN_CONDENSED=0` | the 15 composites and `context_packet` (16 tools), plus `context_assemble` (17) when `CAIRN_CONTEXT_WIRE` is set |

In condensed mode the other tools are reached through `cairn_call(tool=..., args={...})`, and `cairn_tools()` lists them with their descriptions. The server dispatches any registered name, including the aliases, whether or not it is listed.

## Standalone tools

Listed in both modes.

### `cairn_store`

Store a memory: why, not how. The repo, git history and PRs carry how. Store why something was done, why it was done that way and what was rejected, lessons learned on the way (gotchas: symptom, cause, fix), contracts between repos or services, environment facts, and user preferences ('remember this'). Not what shipped or what you did. Give a one-line summary; it is what later agents see.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `content` | string | yes | Memory content (also accepts 'text' as alias) |
| `text` | string | no | Alias for content |
| `summary` | string | no | One line, at most 280 characters, that stands alone: the claim or rule, not the story. Derived from content if omitted. |
| `paths` | array of string | no | Repo-relative files this memory is about. |
| `event_type` | string | no | Type: memory (default), session_summary, task_completion, error_pattern, lesson_learned, decision, user_preference, constraint, advisor_insight |
| `metadata` | object | no | Additional metadata |
| `session_id` | string | no |  |
| `project` | string | no |  |
| `priority` | integer; 1 to 5 | no | Memory priority 1-5 (5=highest). Auto-set from event type if omitted. |
| `entity_id` | string | no | Scope this memory to an entity (e.g., 'acme'). Omit for unscoped. |
| `agent_type` | string | no | Agent type for sub-agent memory scoping (e.g., 'code-reviewer', 'test-runner'). |
| `derived_from` | string | no | Node ID of the parent memory this was derived from. Creates a 'derived_from' edge for lineage tracking. |
| `source_uri` | string | no | External source reference (e.g., Slack URL, Google Doc ID, git commit SHA, X post URL). Enables provenance tracking. |
| `status` | string; one of `active`, `superseded`, `speculative`, `archived` | no | Memory lifecycle status. Default 'active'. Use 'speculative' for unverified claims, 'archived' for intentionally preserved but inactive. |
| `items` | array of object | no | Batch mode: list of {content, event_type, metadata} dicts. When provided, stores all items. Other top-level params ignored. |

### `cairn_query`

Search memories. Modes: 'semantic' (default) for meaning-based search, 'phrase' for exact substring match, 'regex' for regular-expression match, 'timeline' for recent memories grouped by day, 'browse' for listing by type/session/recent.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `query` | string | no | Search query (exact phrase when mode='phrase', regex pattern when mode='regex'). Not required for mode='timeline' or mode='browse'. |
| `ids` | array of string | no | Return the full text of these memories (ids or id prefixes as shown in results). Other params ignored. |
| `mode` | string; one of `semantic`, `phrase`, `regex`, `timeline`, `browse`, `unified` | no | Search mode: 'semantic' (default), 'phrase' for exact match, 'regex' for regular-expression match (newest first), 'timeline' for recent memories by day, 'browse' for listing, 'unified' for a cross-search view of memories |
| `limit` | integer; default `10` | no |  |
| `event_type` | string | no | Filter by event type (also used as type filter in semantic mode for scoped search) |
| `project` | string | no | Only memories stored under this project (a slug, or a path reduced to its repository's slug; case-insensitive). Memories without a project never match. Applies to every mode. |
| `session_id` | string | no |  |
| `context_file` | string | no | Current file being edited (boosts results) |
| `context_tags` | array of string | no | Context tags for boosting |
| `filter_tags` | array of string | no | Hard filter: ALL tags must match (AND logic) |
| `temporal_range` | array of string | no | [start_iso, end_iso] date range filter |
| `entity_id` | string | no | Only memories with exactly this entity_id; memories without an entity never match. Omit for all. Applies to every mode. |
| `agent_type` | string | no | Filter to agent type. Omit for all. |
| `case_sensitive` | boolean; default `False` | no | Case-sensitive (only for mode='phrase' or mode='regex', default false) |
| `days` | integer; default `7` | no | Days to look back (only for mode='timeline', default 7) |
| `limit_per_day` | integer; default `10` | no | Max per day (only for mode='timeline', default 10) |
| `browse_by` | string; one of `type`, `session`, `recent` | no | Browse dimension (only for mode='browse'): 'type' lists by event_type, 'session' lists by session_id, 'recent' lists most recent memories |
| `context` | string; one of `general`, `error_debug`, `file_edit`, `planning`, `review` | no | Retrieval context for tuned scoring. 'error_debug' boosts error patterns, 'planning' boosts decisions, 'review' boosts lessons, 'file_edit' boosts file-related memories. |
| `perspective` | string; one of `implementation`, `critique`, `verification` | no | Behavioral diversity lens. Biases retrieval toward different memory types: 'implementation' boosts errors/lessons/code, 'critique' boosts constraints/preferences/contradictions, 'verification' boosts decisions/benchmarks/evaluations. Auto-set from session role in multi-agent mode. |
| `strength_min` | number; 0.0 to 1.0 | no | Minimum strength score (0.0-1.0). Filters out weak/decayed memories. |
| `memory_type` | string; one of `episodic`, `semantic`, `procedural` | no | Filter by memory type: 'episodic' (session events), 'semantic' (facts/decisions), 'procedural' (lessons/rules). |
| `include_contradicted` | boolean | no | If true, return only memories that have been contradicted by newer memories. Useful for data quality auditing. |
| `valid_at` | string | no | ISO datetime. Return only memories that were valid at this point in time. Enables temporal queries like 'what did we know before session X?' |
| `status` | string; one of `active`, `superseded`, `speculative`, `archived` | no | Filter by memory lifecycle status. Default: returns all statuses. Use 'active' to exclude superseded/archived. |

### `cairn_welcome`

Session startup briefing. Call at the beginning of every session to load recent context, active reminders, and user profile. Returns what the agent needs to continue where the last session left off.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `session_id` | string | no |  |
| `project` | string | no |  |

### `cairn_protocol`

Retrieve your operating rules and behavioral guidelines for this session. Returns context-sensitive instructions covering memory usage, coordination, reminders, and workflow. In multi-agent mode, includes a session role (primary/challenger/verifier) for behavioral diversity. Call after cairn_welcome at session start, or on-demand for a specific section.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `section` | string | no | Section: 'memory', 'coordination', 'coordination_gate', 'teamwork', 'context', 'reminders', 'diagnostics', 'entity', 'heuristics', 'git', 'what_next'. Groups: 'solo', 'multi_agent', 'full', 'minimal'. |
| `project` | string | no | Project path for context-sensitive rules. |
| `session_id` | string | no | Session ID for role assignment in multi-agent mode. |

## Meta-tools

Listed in condensed mode. `cairn_call` cannot call `cairn_call` or `cairn_tools`.

### `cairn_tools`

List available Cairn tools or get the full schema for a specific tool. Call with no args to see all tool names and descriptions. Call with tool='name' to get its full input schema so you know what arguments to pass to cairn_call.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `tool` | string | no | Tool name to get full schema for. Omit to list all tools. |

### `cairn_call`

Execute any Cairn tool by name. Use cairn_tools() first to discover available tools and their parameters. Example: cairn_call(tool='cairn_query', args={'query': 'auth decisions', 'mode': 'semantic'})

| Parameter | Type | Required | Description |
|---|---|---|---|
| `tool` | string | yes | Tool name to execute, e.g. 'cairn_query', 'cairn_checkpoint', 'cairn_memory' |
| `args` | object | no | Arguments to pass to the tool. Use cairn_tools(tool='name') to see accepted parameters. |

## Composite tools

Listed with `CAIRN_CONDENSED=0`; otherwise reached through `cairn_call`. Where a tool has an `action` parameter, the action selects the operation and the remaining parameters apply to that action.

### `cairn_checkpoint`

Save a task checkpoint: captures current plan, progress, files touched, decisions, and key context. Enables seamless session continuity.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `task_title` | string | yes | Brief title of the current task |
| `plan` | string | no | Current plan or goals |
| `progress` | string | yes | What's been completed, in progress, remaining |
| `files_touched` | object | no | Map of file paths to change summaries |
| `decisions` | array of string | no | Key technical decisions |
| `key_context` | string | no | Critical context for continuation |
| `next_steps` | string | no | What to do next |
| `session_id` | string | no |  |
| `project` | string | no |  |

### `cairn_resume_task`

Resume a previously checkpointed task. Retrieves the latest checkpoint with full plan, progress, files, decisions, and next steps.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `task_title` | string | no | Title of the task to resume (semantic search) |
| `project` | string | no | Project path to filter checkpoints |
| `verbosity` | string; one of `full`, `summary`, `minimal` | no | full=everything, summary=plan+progress+next, minimal=next steps only |
| `limit` | integer | no | Number of checkpoints to retrieve (default 1) |

### `cairn_memory`

Manage a specific memory by ID: fetch its full untruncated content (action='get' — resolves the truncated id prefixes shown in [MEMORY] surfacing blocks and context packets), edit its content, delete it, mark it as superseded, mark it as helpful/unhelpful/outdated, find similar memories, traverse relationship edges, link two memories, or list flagged memories for review. Use when acting on an individual memory rather than searching broadly.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `get`, `edit`, `delete`, `feedback`, `similar`, `traverse`, `link`, `flagged`, `check_contradictions`, `supersede` | yes | Operation to perform |
| `memory_id` | string | no | Memory node ID (required for most actions, not required for 'flagged' or 'check_contradictions'). action='get' also accepts a unique id prefix of >=8 chars, as printed by surfacing blocks and context packets |
| `include_related` | boolean; default `True` | no | Include a 1-hop edge summary (only for action='get') |
| `new_content` | string | no | New content (for action='edit') or content to check (for action='check_contradictions') |
| `rating` | string | no | helpful, unhelpful, or outdated (only for action='feedback') |
| `reason` | string | no | Optional explanation (for action='feedback' or action='supersede') |
| `limit` | integer; default `5` | no | Max results (default 5) |
| `max_hops` | integer; default `2` | no | Traversal depth 1-5 (default 2, only for action='traverse') |
| `min_weight` | number; default `0.0` | no | Min edge weight 0.0-1.0 (default 0.0, only for action='traverse') |
| `edge_types` | array of string | no | Filter by edge type: related, contradicts, supersedes, evolves (only for action='traverse') |
| `target_id` | string | no | Target memory ID (for action='link' or action='supersede') |
| `edge_type` | string; one of `related`, `contradicts`, `supersedes`, `evolves` | no | Edge type (only for action='link', default 'related') |
| `weight` | number | no | Edge weight 0.0-1.0 (only for action='link', default 1.0) |

### `cairn_profile`

Read or update the user's persistent profile (name, preferences, working style) or list all stored preferences. The profile persists across sessions and informs agent behavior. Default action is 'read'.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `read`, `update`, `list_preferences`; default `read` | no | read (default), update, or list_preferences |
| `update` | object | no | Profile fields to merge (only for action='update') |

### `cairn_remind`

Manage time-based reminders: set new reminders, list active ones, or dismiss by ID.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `set`, `list`, `dismiss`; default `set` | no | set (default), list, or dismiss |
| `text` | string | no | What to be reminded about (for action='set') |
| `duration` | string | no | When to remind, e.g. '1h', '30m', '2d' (for action='set') |
| `context` | string | no | Optional context (for action='set') |
| `session_id` | string | no |  |
| `project` | string | no |  |
| `status` | string; one of `pending`, `fired`, `dismissed`, `all` | no | Filter (for action='list') |
| `reminder_id` | string | no | Reminder ID (for action='dismiss') |
| `entity_id` | string | no | Scope reminders to entity (for action='list'). Omit for all. |

### `cairn_maintain`

System housekeeping and constraint management. Use 'health' to check database size and integrity, 'consolidate' to prune stale memories, 'compact' to merge near-duplicates, 'discover_connections' to actively find and link related memories (generates cross-type insights), 'backup'/'restore' for data safety, 'clear_session' to purge a session's data, 'synthesize_insights' to generate system insights, 'backfill_embeddings' to fill missing vectors, 'job_status' to poll a previously submitted async job, 'list_constraints'/'check_constraint'/'save_constraints' to manage file constraint rules. Long-running actions (consolidate, compact, backup, restore, discover_connections, synthesize_insights, backfill_embeddings) return a job_id immediately and run in the background to avoid client RPC timeouts; poll with action='job_status'. Pass wait=true to block instead.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `health`, `consolidate`, `compact`, `discover_connections`, `backup`, `restore`, `clear_session`, `synthesize_insights`, `backfill_embeddings`, `job_status`, `list_constraints`, `check_constraint`, `save_constraints` | yes | Maintenance operation |
| `warn_mb` | number; default `350` | no | Warning threshold MB (health, default 350) |
| `critical_mb` | number; default `800` | no | Critical threshold MB (health, default 800) |
| `max_nodes` | integer; default `10000` | no | Max expected nodes (health, default 10000) |
| `prune_days` | integer; default `14` | no | Prune zero-access older than N days (consolidate, default 14) |
| `max_summaries` | integer; default `50` | no | Max session summaries (consolidate, default 50) |
| `event_type` | string; default `lesson_learned` | no | Type to compact (compact, default lesson_learned) |
| `similarity_threshold` | number; default `0.6` | no | Jaccard similarity 0.0-1.0 (compact, default 0.6) |
| `min_cluster_size` | integer; default `3` | no | Min cluster size (compact, default 3) |
| `dry_run` | boolean; default `False` | no | Preview only (compact/discover_connections, default false) |
| `lookback_hours` | integer; default `24` | no | Hours to look back for discover_connections (default 24) |
| `filepath` | string | no | File path (backup/restore) |
| `clear_existing` | boolean; default `True` | no | Clear before restore (default true) |
| `session_id` | string | no | Session to purge (clear_session) |
| `file_path` | string | no | File path to check (only for action='check_constraint') |
| `rules` | array of object | no | Constraint rules to save (only for action='save_constraints'). Each: {pattern, constraint, severity} |
| `batch_size` | integer; default `50` | no | Batch size (only for action='backfill_embeddings', default 50) |
| `wait` | boolean; default `False` | no | If true, block until the action finishes and return the full result. If false (default for long-running actions), return a job_id immediately and run in the background. |
| `job_id` | string | no | Job id returned by a prior async submission (only for action='job_status') |

### `cairn_stats`

View analytics: memory breakdown by type, per-session statistics, weekly digest, forgetting audit log, deduplication stats, access rate trends, milestones, unified diagnostic report, and tool utilization monitoring.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `types`, `sessions`, `digest`, `forgetting_log`, `dedup`, `milestones`, `access_rate`, `diagnostic`, `graph_stats`, `utilization` | yes | Which stats/insights to retrieve. 'diagnostic' returns a unified health/value report. 'utilization' shows tool usage vs defined tools. |
| `days` | integer; default `7` | no | Days for digest (default 7) |
| `limit` | integer; default `50` | no | Max entries for forgetting_log (default 50) |
| `reason` | string | no | Filter forgetting_log by reason |

### `cairn_reflect`

Analyze memory quality and knowledge evolution. 'contradictions' finds conflicting memories on a topic, 'evolution' traces how understanding changed over time, 'stale' surfaces old never-accessed memories for review.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `action` | string; one of `contradictions`, `evolution`, `stale` | yes | Analysis to perform |
| `topic` | string | no | Topic to analyze (required for contradictions/evolution) |
| `limit` | integer; default `20` | no | Max memories to analyze (default 20 for contradictions/evolution, 30 for stale) |
| `days` | integer; default `30` | no | Look-back window for stale action (default 30) |
| `min_age_days` | integer; default `14` | no | Minimum age in days to be considered stale (default 14) |
| `entity_id` | string | no | Scope to entity. Omit for all. |

### `cairn_consult_gpt`

Consult GPT for a second opinion on hard problems. Use when stuck (10+ min or 3+ failed approaches), facing irreversible architecture decisions, debugging dead ends, cross-validating fragile solutions, or bridging domain expertise gaps. Do NOT use for simple tasks, speed-sensitive work, or when tests already pass.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `prompt` | string | yes | The question or problem to consult GPT about. |
| `context` | string | no | Supporting context: code snippets, error messages, constraints. Kept separate from prompt for clarity. |
| `system` | string | no | Override the system prompt for domain-specific framing (default: generic second-opinion prompt). |
| `temperature` | number; 0.0 to 2.0 | no | Sampling temperature: 0.0-0.3 for factual, 0.5-0.7 for design, 0.7-1.0 for brainstorming (default: 0.7). |
| `max_tokens` | integer; 1 to 16384 | no | Max response tokens (default: 4096, max: 16384). |

### `cairn_consult_claude`

Consult Claude for a second opinion on hard problems (for non-Anthropic agents). Use when stuck (10+ min or 3+ failed approaches), facing irreversible architecture decisions, debugging dead ends, cross-validating fragile solutions, or bridging domain expertise gaps. Do NOT use for simple tasks, speed-sensitive work, or when tests already pass.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `prompt` | string | yes | The question or problem to consult Claude about. |
| `context` | string | no | Supporting context: code snippets, error messages, constraints. Kept separate from prompt for clarity. |
| `system` | string | no | Override the system prompt for domain-specific framing (default: generic second-opinion prompt). |
| `temperature` | number; 0.0 to 2.0 | no | Sampling temperature: 0.0-0.3 for factual, 0.5-0.7 for design, 0.7-1.0 for brainstorming (default: 0.7). |
| `max_tokens` | integer; 1 to 16384 | no | Max response tokens (default: 4096, max: 16384). |

### `cairn_review`

Review a code diff with multi-agent specialist panel. Uses Cairn memory for codebase context, team conventions, and past incident awareness. Returns findings sorted by severity with confidence scores.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `diff` | string | yes | Unified diff text to review (from git diff, PR, or raw text) |
| `repo` | string | no | Repository name for context lookup |
| `mode` | string; one of `strict`, `normal`, `verbose`; default `normal` | no | Filtering mode: strict (critical+major only), normal (default, >=70% confidence), verbose (all findings) |
| `agents` | array of string | no | Agent types to run: correctness, security, performance, consistency, blast_radius. Default: all. |
| `summarize_only` | boolean; default `False` | no | If true, return only a fast deterministic summary (no LLM review). Good for quick risk assessment. |
| `session_id` | string | no |  |
| `entity_id` | string | no |  |

## Context tools

Defined in `src/cairn/server/context_tool_schemas.py`. `context_packet` backs the same packet the surfacing hooks render.

### `context_packet`

Build a compact task-aware memory packet for the current work. Combines retrieval seeds, graph chains, safety filtering, warning receipts, and token-budgeted markdown.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `task` | string | no | Current task or user intent to retrieve context for. |
| `files` | array of string | no | Relevant file paths. Used as retrieval and packet-title hints. |
| `scope` | object | no | Scope this assembly. All fields optional; combine as needed. |
| `mode` | string; one of `before_edit`, `planning`, `debug`, `review`, `command` | no | Retrieval surface hint. Default: before_edit. |
| `budget_tokens` | integer; 120 to 4000 | no | Approximate packet budget. Default: 800. |
| `max_sensitivity` | string; one of `public`, `internal`, `confidential`, `restricted` | no | Maximum sensitivity allowed in the packet. Default: restricted. |
| `include_receipt` | boolean | no | Include packet usage/token receipt. Default: true. |

### `context_assemble`

Assemble Cairn's active context as structured sections plus a pre-rendered markdown blob. Harness-agnostic; clients splice into their own system prompt. For Claude Code, cairn_welcome remains the richer briefing surface.

| Parameter | Type | Required | Description |
|---|---|---|---|
| `scope` | object | no | Scope this assembly. All fields optional; combine as needed. |
| `sections` | array of string | no | Optional filter. Default: all 6 sections (active_reminders, active_constraints, recent_decisions, top_lessons, user_preferences, user_facts). Unknown ids ignored. |
| `since` | string | no | ISO-8601 lower bound for recent_decisions and top_lessons. Default: 7 days ago. |

## Callable-only aliases and granular handlers

These have no advertised schema. They exist for older clients and scripts; most are the handler that a composite action calls. Prefer the composite form in new code.

| Name | Behavior | Composite form |
|---|---|---|
| `cairn_briefing` | Combined welcome + protocol in a single call (saves round-trips). | `cairn_welcome` then `cairn_protocol` |
| `cairn_habits` | Removed. Always returns an error saying behavioral pattern analysis is not available in this build. | none |
| `cairn_remember` | Store a memory with optional type and metadata. | `cairn_store` (this alias sets `event_type` to `user_preference` when none is given) |
| `cairn_save_profile` | Read or update the user profile, or list preferences. | `cairn_profile` `action=update` (this alias also accepts `profile` for `update`) |
| `cairn_phrase_search` | Search memories — semantic (default), exact phrase match, timeline, or browse. | `cairn_query` `mode=phrase` (this alias maps `phrase` to `query`) |
| `cairn_delete_memory` | Delete a specific memory by its ID. | `cairn_memory` `action=delete` |
| `cairn_edit_memory` | Edit the content of a specific memory. | `cairn_memory` `action=edit` |
| `cairn_list_preferences` | List all stored user preferences. | `cairn_profile` `action=list_preferences` |
| `cairn_health` | Detailed health check with memory usage, warnings, and recommendations. | `cairn_maintain` `action=health` |
| `cairn_backup` | Export or import memories (backup/restore). | `cairn_maintain` `action=backup` or `restore` (this handler takes `mode` as `export` or `import`) |
| `cairn_feedback` | Record feedback on a surfaced memory. | `cairn_memory` `action=feedback` |
| `cairn_clear_session` | Clear all memories for a session. | `cairn_maintain` `action=clear_session` |
| `cairn_similar` | Find memories similar to a given memory. | `cairn_memory` `action=similar` |
| `cairn_timeline` | Show memory timeline grouped by day. | `cairn_query` `mode=timeline` |
| `cairn_consolidate` | Run memory consolidation: prune stale entries, cap summaries, clean edges. | `cairn_maintain` `action=consolidate` |
| `cairn_traverse` | Traverse the memory relationship graph from a starting memory. | `cairn_memory` `action=traverse` |
| `cairn_compact` | Compact related memories into consolidated knowledge nodes. | `cairn_maintain` `action=compact` |
| `cairn_forgetting_log` | Retrieve the forgetting audit log. | `cairn_stats` `action=forgetting_log` |
| `cairn_type_stats` | Get memory counts grouped by event type. | `cairn_stats` `action=types` |
| `cairn_session_stats` | Get memory counts grouped by session ID. | `cairn_stats` `action=sessions` |
| `cairn_weekly_digest` | Generate a weekly knowledge digest with stats, trends, and highlights. | `cairn_stats` `action=digest` |
| `cairn_remind_list` | List reminders with status and due times. | `cairn_remind` `action=list` |
| `cairn_remind_dismiss` | Dismiss a reminder by ID. | `cairn_remind` `action=dismiss` |
