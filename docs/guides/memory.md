# Working with Memory

## Overview

Cairn stores memories in one local SQLite database, so every agent session on the machine reads and writes the same store. Each memory has:

- **Event type**: `decision`, `lesson_learned`, `error_pattern`, `user_preference`, `constraint`, `task_completion`, `session_summary`, `advisor_insight`, or plain `memory`. The type sets the dedup threshold, search weight, decay rate and TTL.
- **Summary**: one line, at most 280 characters, that stands alone. It is what later agents see in search results. Cairn derives one from the content if you omit it.
- **Priority**: 1 to 5 (5 is highest). Set from the event type if omitted: `constraint`, `checkpoint` and `user_preference` are 5; `decision`, `lesson_learned` and `error_pattern` are 4; `task_completion` is 3; `session_summary` is 2.
- **Project and session**: used to prefer the current project when searching.
- **Paths**: repo-relative files the memory is about, so reading or editing one of those files surfaces it.
- **Entity scope**: optional `entity_id` (for example `acme`). Queries that pass an `entity_id` match only memories with exactly that id, and memories without an entity never match.

A query runs over four channels (vector similarity, BM25 through FTS5, a time range, and tags and entities), fuses them with Reciprocal Rank Fusion, and reranks the top results with a local cross-encoder. The embedding model is `gte-modernbert-base`. See [architecture](../architecture.md#search-pipeline).

Use memory to persist why, not how; the repo and git history carry how. Store why something was done, why it was done that way and what was rejected, lessons learned on the way (gotchas: symptom, cause, fix), contracts between repos or services, environment facts, and user preferences.

## Quick Example

```
# Store a decision
cairn_store(
    content="Use PostgreSQL for the analytics service: need window functions and JSONB",
    summary="Analytics service uses PostgreSQL for window functions and JSONB",
    event_type="decision",
)

# Query later
cairn_query(query="database choice for analytics")

# Fetch the full text of a result by id
cairn_query(ids=["<id from the result>"])
```

## Tools

The server defines 15 tools and lists six of them by default; the rest are reached through `cairn_call`. The [MCP tools reference](../reference/mcp-tools.md) has every parameter.

| Tool | Use it to |
|------|-----------|
| `cairn_store` | Store a memory (or a batch with `items`) |
| `cairn_query` | Search (`mode`: `semantic`, `phrase`, `regex`, `timeline`, `browse`, `unified`) or fetch by `ids` |
| `cairn_memory` | Act on one memory by id: `get`, `edit`, `delete`, `feedback`, `similar`, `traverse`, `link`, `flagged`, `check_contradictions`, `supersede` |
| `cairn_welcome`, `cairn_protocol` | Open a session: briefing, then operating rules |
| `cairn_checkpoint`, `cairn_resume_task` | Save and restore task state across sessions |
| `cairn_profile` | Read or update the user profile, or list preferences |
| `cairn_remind` | Set, list or dismiss time-based reminders |
| `cairn_maintain` | Health, consolidation, compaction, backup and restore, constraints |
| `cairn_stats` | Type and session counts, digest, forgetting log, diagnostics |
| `cairn_reflect` | Contradictions, how understanding changed, stale memories |

## Common Workflows

### Storing Memories

Memories enter the system three ways.

**1. Explicit store.** When the user says "remember this", store a `user_preference`:
```
cairn_store(content="Deploy window is Tuesdays 2-4pm PST", event_type="user_preference")
```

**2. Typed store with metadata.** For structured capture:
```
cairn_store(
    content="Switched from REST to gRPC for inter-service calls: 3x latency improvement",
    summary="Inter-service calls use gRPC (3x lower latency than REST)",
    event_type="decision",
    priority=4,
    paths=["services/billing/client.py"],
    entity_id="acme",
)
```

**3. Auto-capture.** Hooks capture failed commands as error patterns, decisions stated in prompts, and end-of-session summaries. No manual action is needed. Restated facts are deduplicated, and a close variant has its new sentences appended to the existing memory.

### Querying Memories

**Semantic search** finds conceptually related memories:
```
cairn_query(query="authentication flow for mobile app")
```

**Filtered search** narrows by type, tags, entity or time:
```
cairn_query(
    query="database migration",
    event_type="decision",
    filter_tags=["postgres"],
    entity_id="acme",
    temporal_range=["2026-01-01", "2026-02-01"],
)
```

**Context-aware search** boosts results relevant to what you are editing:
```
cairn_query(
    query="error handling patterns",
    context_file="src/api/handler.py",
    context_tags=["python", "fastapi"],
)
```

**Exact phrase search** is for specific strings, error messages and identifiers:
```
cairn_query(query="ECONNREFUSED", mode="phrase", event_type="error_pattern")
```

**Timeline and browse** show what was captured recently:
```
cairn_query(mode="timeline", days=7, limit_per_day=10)
cairn_query(mode="browse", browse_by="type")
```

Results are one-line summaries with ids. Pass the ids back as `cairn_query(ids=[...])`, or call `cairn_memory(action="get", memory_id=...)`, for the full text.

### Working on One Memory

```
cairn_memory(action="feedback", memory_id="<id>", rating="helpful")
cairn_memory(action="feedback", memory_id="<id>", rating="outdated", reason="We switched to Redis")
cairn_memory(action="similar", memory_id="<id>", limit=5)
cairn_memory(action="traverse", memory_id="<id>", max_hops=2, min_weight=0.3)
cairn_memory(action="link", memory_id="<id>", target_id="<other id>", edge_type="related")
cairn_memory(action="supersede", memory_id="<old id>", reason="Replaced by the Redis decision")
```

Feedback affects retrieval scoring: `helpful` raises a memory, `unhelpful` and `outdated` dampen it. `edge_type` for `link` is one of `related`, `contradicts`, `supersedes` or `evolves`.

### Memory Types and TTLs

`EVENT_TYPE_TTL` in `src/cairn/types.py` maps event types to a TTL.

| Event Type | TTL | Default priority |
|------------|-----|------------------|
| `session_summary` | 90 days | 2 |
| `task_completion` | 90 days | 3 |
| `checkpoint` | 7 days | 5 |
| `decision` | permanent | 4 |
| `lesson_learned` | permanent | 4 |
| `error_pattern` | permanent | 4 |
| `user_preference` | permanent | 5 |
| `constraint` | permanent | 5 |
| `advisor_insight` | permanent | 3 |

Separately, strength decays exponentially with a per-type half-life, and access slows decay. Decisions, preferences, constraints and error patterns do not decay. A memory below the strength floor with no access history is superseded, and the removal is written to the forgetting log (`cairn_stats` with `action="forgetting_log"`).

### Checkpoint and Resume

When the context window is getting full, or at a milestone, checkpoint your work:

```
cairn_checkpoint(
    task_title="API redesign Phase 2",
    plan="Migrate all endpoints to v2 schema",
    progress="Completed users and orders endpoints. Auth endpoints remain.",
    files_touched={"src/api/users.py": "Migrated to v2 schema", "src/api/orders.py": "Migrated to v2 schema"},
    decisions=["Keep backward compat for v1 until March", "Use Pydantic v2 model_validator"],
    key_context="V2 schema uses camelCase keys. Auth endpoints depend on the new JWT middleware.",
    next_steps="Migrate src/api/auth.py and src/api/billing.py, then update integration tests.",
)
```

In a new session, resume where you left off:

```
cairn_resume_task(task_title="API redesign", verbosity="full")
```

`verbosity` is `full` (the default), `summary` or `minimal`.

### Maintenance

`cairn_maintain` takes an `action`. Long-running actions (`consolidate`, `compact`, `backup`, `restore`, `discover_connections`, `synthesize_insights`, `backfill_embeddings`) return a `job_id` and run in the background; poll with `action="job_status"`, or pass `wait=true` to block.

```
cairn_maintain(action="health")
cairn_maintain(action="consolidate", prune_days=30, max_summaries=50)
cairn_maintain(action="compact", event_type="lesson_learned", similarity_threshold=0.6, dry_run=True)
cairn_maintain(action="backup", filepath="cairn-backup.json")
cairn_maintain(action="job_status", job_id="<job id>")
```

Cairn also runs consolidation, compaction, backup and a health check on a schedule; see [configuration](../getting-started/configuration.md#auto-maintenance).

`cairn_stats` reports on the store:

```
cairn_stats(action="types")
cairn_stats(action="digest", days=7)
cairn_stats(action="forgetting_log", limit=20)
```

## Tips

- **Query before you work.** Run `cairn_query` at the start of non-trivial tasks to surface prior decisions, gotchas and lessons.
- **Search for an error before debugging it.** Use `mode="phrase"` on the error message.
- **Write the summary.** It is what later agents see; a good one means they rarely need the full text.
- **Let hooks do the work.** Auto-capture covers failed commands, stated decisions and session summaries.
- **Checkpoint early.** Do not wait until the context window is full.
- **Scope with `entity_id` and `project`.** If you work across several organizations or projects, scope memories to keep contexts separate.
- **Rate memories.** `cairn_memory` with `action="feedback"` directly affects future retrieval scoring.
- **Narrow with `temporal_range`.** If you know roughly when something happened, add it to avoid old, irrelevant memories.
- **Back up before risky operations.** `cairn_maintain(action="backup", ...)` or `cairn backup` writes a copy; the scheduled backup keeps the last five.
