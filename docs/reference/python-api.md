# Python API

`cairn.bridge` public API: 38 functions. The signatures below are read from the code.

This is the main programmatic interface used internally by the MCP handlers. All functions are importable from `cairn.bridge`.

```python
from cairn.bridge import store, query, remember, auto_capture
```

---

## Core

| Function | Signature | Description |
|----------|-----------|-------------|
| `store` | `store(content, event_type='memory', metadata=None, session_id=None, project=None, entity_id=None, agent_type=None) -> str` | Store a memory with metadata. Wraps `auto_capture` with a default event type. |
| `remember` | `remember(text, session_id=None, entity_id=None) -> str` | Store a permanent memory as `user_preference` type. |
| `auto_capture` | `auto_capture(content, event_type, metadata=None, session_id=None, project=None, ttl_override=None, entity_id=None, agent_type=None) -> str` | Primary ingestion function. Handles dedup (SHA256 + Jaccard), evolution (appends to similar memories), auto-tagging, auto-relating, and blocklist filtering. |
| `delete_memory` | `delete_memory(memory_id) -> Dict[str, Any]` | Delete a memory by its node ID. Returns `{"success": bool}`. |
| `edit_memory` | `edit_memory(memory_id, new_content) -> Dict[str, Any]` | Update a memory's content and regenerate its embedding. |

---

## Query

| Function | Signature | Description |
|----------|-----------|-------------|
| `query` | `query(query_text, limit=10, session_id=None, project=None, event_type=None, context_file=None, context_tags=None, filter_tags=None, temporal_range=None, entity_id=None, agent_type=None, scope=None, surfacing_context=None, perspective=None, strength_min=None, memory_type=None, include_contradicted=False, valid_at=None, status=None) -> str` | Search memories: vector and full-text candidates are fused and reranked (see [architecture](../architecture.md#search-pipeline)). Returns markdown-formatted results. |
| `query_structured` | `query_structured(query_text, limit=10, session_id=None, project=None, event_type=None, context_file=None, context_tags=None, filter_tags=None, temporal_range=None, entity_id=None, agent_type=None, surfacing_context=None, strength_min=None, memory_type=None, include_contradicted=False, valid_at=None) -> List[Dict[str, Any]]` | Same search pipeline as `query` but returns structured dicts instead of markdown. |
| `phrase_search` | `phrase_search(phrase, limit=10, event_type=None, project=None, case_sensitive=False, entity_id=None) -> str` | Exact substring match via FTS5 full-text search. |
| `find_similar_memories` | `find_similar_memories(memory_id, limit=5) -> str` | Find memories similar to a given memory by embedding distance. |

---

## Session

| Function | Signature | Description |
|----------|-----------|-------------|
| `welcome` | `welcome(session_id=None, project=None) -> Dict[str, Any]` | Session briefing with relevant memories and project context. |
| `get_session_context` | `get_session_context(project=None, exclude_session=None, limit=5) -> Dict[str, Any]` | Gather the data used for the session-start briefing: recent memories for a project, excluding one session. |
| `clear_session` | `clear_session(session_id) -> Dict[str, Any]` | Delete all memories associated with a session. |
| `batch_store` | `batch_store(items) -> Dict[str, Any]` | Store multiple memories in a single call. Each item is a dict with `content` and optional `event_type`, `metadata`, etc. |

---

## Health and Stats

| Function | Signature | Description |
|----------|-----------|-------------|
| `check_health` | `check_health(warn_mb=350, critical_mb=800, max_nodes=10000) -> <class 'str'>` | Memory health check: RSS, node counts, cache stats, warnings. Returns markdown, not a dict. |
| `status` | `status() -> Dict[str, Any]` | Machine-readable status: `ok`, `status`, `node_count`, `memory_mb`, `db_size_mb`, `warnings`, `store_path`, `backend`, `vec_enabled`. |
| `get_dedup_stats` | `get_dedup_stats() -> Dict[str, Any]` | Deduplication statistics (duplicates found, evolved, blocked). |
| `type_stats` | `type_stats() -> Dict[str, int]` | Memory counts grouped by event type. |
| `session_stats` | `session_stats() -> Dict[str, int]` | Memory counts grouped by session (top 20). |
| `get_activity_summary` | `get_activity_summary(days=7) -> Dict[str, Any]` | Recent session activity overview. |

---

## Profile

| Function | Signature | Description |
|----------|-----------|-------------|
| `get_profile` | `get_profile() -> Dict[str, Any]` | Read `profile.json` from the Cairn home and add the `user_preference` memories under `preferences_from_memory`. |
| `save_profile` | `save_profile(profile) -> <class 'bool'>` | Write the profile to `profile.json` atomically. |
| `extract_preferences` | `extract_preferences(text) -> Dict[str, Any]` | Extract preference signals from free text and store them. |
| `list_preferences` | `list_preferences() -> List[Dict[str, Any]]` | List all stored user preferences. |

---

## Lessons

| Function | Signature | Description |
|----------|-----------|-------------|
| `get_cross_session_lessons` | `get_cross_session_lessons(task=None, project_path=None, exclude_session=None, limit=5, agent_type=None, context_file=None, context_tags=None) -> List[Dict[str, Any]]` | Top lessons from past sessions, for injection into a new one. |
| `get_cross_project_lessons` | `get_cross_project_lessons(task=None, exclude_project=None, exclude_session=None, limit=5, agent_type=None) -> List[Dict[str, Any]]` | Lessons across all projects. |

---

## Maintenance

| Function | Signature | Description |
|----------|-----------|-------------|
| `consolidate` | `consolidate(prune_days=14, max_summaries=50) -> <class 'str'>` | Prune stale low-value memories, cap session summaries, clean orphaned edges. Auto-backs up before running. |
| `compact` | `compact(event_type='lesson_learned', similarity_threshold=0.6, min_cluster_size=3, dry_run=False) -> <class 'str'>` | Cluster similar memories (Jaccard similarity) and create summary nodes. Originals are marked as superseded. |
| `deduplicate` | `deduplicate(event_type='lesson_learned', similarity_threshold=0.8, dry_run=False, session_id=None) -> Dict[str, Any]` | Find and merge duplicate memories by Jaccard similarity. `dry_run=True` only reports. |
| `timeline` | `timeline(days=7, limit_per_day=10, project=None, entity_id=None) -> str` | Memory timeline grouped by day. |
| `traverse` | `traverse(memory_id, max_hops=2, min_weight=0.0, edge_types=None) -> str` | BFS traversal of the memory relationship graph (max 5 hops). |

---

## Export and Import

| Function | Signature | Description |
|----------|-----------|-------------|
| `export_memories` | `export_memories(filepath) -> <class 'str'>` | Export all memories to a JSON file. |
| `import_memories` | `import_memories(filepath, clear_existing=True) -> <class 'str'>` | Import memories from a JSON file. Optionally clears existing data first. |
| `reingest` | `reingest(store_path=None, batch_size=50, skip_types=None) -> Dict[str, Any]` | Reload entries from legacy store.jsonl into the graph system. |

---

## Constraints

| Function | Signature | Description |
|----------|-----------|-------------|
| `check_constraints` | `check_constraints(file_path, project=None) -> List[Dict[str, Any]]` | Check a file against stored project constraints. |
| `list_constraints` | `list_constraints(project=None) -> Dict[str, Any]` | List all constraints for a project. |
| `save_constraints` | `save_constraints(rules, project=None) -> Dict[str, Any]` | Save or update project constraints. |

---

## Feedback

| Function | Signature | Description |
|----------|-----------|-------------|
| `record_feedback` | `record_feedback(memory_id, rating, reason=None) -> Dict[str, Any]` | Rate a memory as helpful, unhelpful, or outdated. Affects future search ranking via feedback dampening. |

---

## Testing

| Function | Signature | Description |
|----------|-----------|-------------|
| `reset_memory` | `reset_memory()` | Close the cached store and clear the welcome cache so the next call reopens it. Used by the tests; it does not delete memories. |

---

## Notes

- All functions are importable from `cairn.bridge`.
- The MCP handlers in `server/handlers.py` call these functions directly.
- `auto_capture` is the primary ingestion path -- `store` and `remember` are convenience wrappers around it.
- Functions returning `str` typically return markdown-formatted output suitable for display in agent conversations.
- Functions returning `dict` or `list` return structured data for programmatic use.
