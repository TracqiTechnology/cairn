# Architecture

---

## System Overview

```
               +---------------------+
               |    Claude Code       |
               |  (or any MCP host)   |
               +----------+----------+
                          | stdio/MCP
               +----------v----------+
               |   Cairn MCP Server   |
               |  15 tools, 6 listed  |
               +----------+----------+
                          |
                          v
         +--------------------------------------+
         |         cairn.db (SQLite)             |
         |  memories | edges | FTS5 | sqlite-vec  |
         +--------------------------------------+
```

One database, one server process. The tool table is `TOOLS` in `src/cairn/server/registry.py`; the [MCP tools reference](reference/mcp-tools.md) lists every tool with its parameters.

The MCP server communicates over stdio by default. Claude Code spawns the process on demand with a 3600-second idle timeout. An HTTP daemon is available through `CAIRN_TRANSPORT` and `cairn serve`.

### Source layout

| Path | Role |
|------|------|
| `src/cairn/server/registry.py` | The tool table: names, handlers, schemas, condensed-mode roles |
| `src/cairn/server/handlers.py` | MCP tool handlers |
| `src/cairn/server/mcp_server.py` | MCP server, transport, condensed-mode listing |
| `src/cairn/server/hook_server/` | Hook daemon that `fast_hook.py` talks to |
| `src/cairn/bridge/` | Store, query, ingest, maintenance and welcome logic the handlers call |
| `src/cairn/sqlite_store/` | SQLite storage engine |
| `src/cairn/schema.py` | Schema creation and migrations |
| `src/cairn/embedding.py` | Embedding generation |

---

## Search Pipeline

A query runs over four channels: vector similarity (`sqlite-vec`, cosine distance), BM25 through FTS5, a time range when the query implies one, and structured tags and entities. Reciprocal Rank Fusion combines the ranked lists, because BM25 scores and cosine similarities are not on comparable scales.

After fusion:

- **Type, feedback and age weighting**: the fused list is reweighted by memory type, feedback, and age.
- **Contextual boosting**: memories that match the query's tags, project, or the file being edited rank higher.
- **Filtering**: expired, superseded and out-of-scope memories are dropped, and results below the score floor are discarded.
- **Reranking**: a local cross-encoder (`ms-marco-MiniLM-L-6-v2`) reranks the top 20. It only takes the top slot when its score is confident. The HTTP daemon stops a rerank after `CAIRN_CE_BUDGET_MS` (1.5 s) and answers in order of similarity. It then leaves reranking out for 30 seconds, because on an overloaded machine the next one would run out of time too.

If nothing clears the score floor, the query returns nothing. [rrf-scoring-analysis.md](rrf-scoring-analysis.md) walks the scoring code in detail as of its date.

---

## Memory Lifecycle

### Ingestion

A new memory passes noise filters first (system output, very short hook captures, raw JSON labeled as a decision). It is then compared with similar memories using per-type thresholds. What remains is embedded, auto-tagged, and stored with a type-based TTL. In the background it is linked to related memories, checked for contradictions, and used to dismiss reminders it resolves.

### Deduplication

- **Exact**: a content hash match.
- **Semantic and per-type**: near-matches are compared using per-type thresholds. A restatement bumps the existing memory, and a close variant has its new sentences appended to the existing memory instead of being stored again.

### Auto-Relate

After storing, `_auto_relate` in `src/cairn/bridge/ingest.py` links the new memory to up to 3 of its most similar existing memories (similarity at least 0.65). Edge types are inferred from metadata: `same_entity`, `evolution`, `temporal_cluster`, and `related` as the fallback for very close matches.

### TTLs

`EVENT_TYPE_TTL` in `src/cairn/types.py` maps each event type to a TTL category.

| Category | TTL | Event types (examples) |
|----------|-----|------------------------|
| Short term | 1 day | `blocked_context`, `session_start`, `context_warning` |
| Checkpoint | 7 days | `checkpoint` |
| Long term | 90 days | `session_summary`, `task_completion`, `session_end`, `user_prompt`, `memory` |
| Permanent | none | `decision`, `lesson_learned`, `error_pattern`, `user_preference`, `constraint`, `advisor_insight`, `project_context`, `project_status` |

### Forgetting

Strength decays exponentially with a per-type half-life, and access slows decay. A memory below the strength floor with no access history is superseded, and the removal is written to `forgetting_log`. Decisions, preferences, constraints and error patterns do not decay.

### Compaction

`cairn_maintain` with `action=compact` clusters related memories, creates summary nodes, and marks the originals as superseded. It reduces noise while preserving knowledge. A cluster never spans projects or entities, and the summary node keeps the scope of the memories it replaces. The scheduled job leaves decisions and lessons alone: the merge picks sentences by rule and cuts the result at 1,000 characters, which loses parts of a ruling or its reason.

### Review

`cairn dream` has the configured LLM read decisions, lessons and rulings in groups of near neighbours and give each a verdict. Memory holds why, git holds how, so what only tells how is a record that can go. A review changes nothing. To archive, run it twice and compare:

```
cairn dream --out 1.json
cairn dream --out 2.json
cairn dream --archive 1.json 2.json            # lists what both call a record
cairn dream --archive 1.json 2.json --apply    # archives it, names the run
cairn dream --undo dream-20261225T170000-1a2b  # makes that run's memories active again
```

An archived memory leaves every search and surfacing path; a running daemon may answer a repeated query from its cache for up to five minutes. It stays in the store with its embedding and edges, and `cairn_query` with its id still returns it. The run is noted in the memory's metadata, so undo does not depend on `forgetting_log`, which is pruned after 90 days. A ruling is never archived, and neither is a memory that changed after the reviews.

A memory that both reviews call mixed holds a reason or lesson inside a record of the work. It can be cut down to that part:

```
cairn dream --shorten 1.json 2.json --out plan.json   # asks the LLM and prints each short text
cairn dream --shorten plan.json --apply               # stores the texts in that file, names the run
```

The LLM sees the original and what each review kept, and writes one text with every point of both. The text is refused when it adds a name or number the original does not have, drops one that a review kept, or saves less than a third; that memory then stays as it is. You can edit the plan or leave memories out with `--keep` before you apply it.

The memory keeps its id, date, scope and edges, so whatever cites it still finds it. Its original goes into the store beside it as an archived memory, named in `metadata.original`, and `--undo` puts it back unless the text was edited since. Its search terms and queries are made again from the short text. A memory is shortened once: each round would lose a little more.

---

## Embedding System

| Property | Value |
|----------|-------|
| Primary model | `gte-modernbert-base` (768 dimensions, CLS pooling) |
| Legacy models | `bge-small-en-v1.5` and `all-MiniLM-L6-v2` (384 dimensions) |
| Runtime | ONNX Runtime, CPU-only |
| CoreML | Disabled (it leaks native memory on long-running processes) |
| Model location | `~/.cache/cairn/models/{model}-onnx/` (`CAIRN_CACHE` moves it) |
| Dimension | `CAIRN_EMBEDDING_DIM`, default 768 |
| Fallback | Hash-based pseudo-embeddings if ONNX is unavailable |

Embeddings are generated in `src/cairn/embedding.py`. The ONNX session is initialized lazily on first use and cached for the process lifetime. A stdio server loads its own copy of the embedder, which takes 1.2 to 1.6 GB; the README describes running one shared HTTP daemon instead.

---

## Graph Structure

Memories form a directed graph:

- **Nodes**: each memory is a node with `node_id`, content, embedding, metadata.
- **Edges**: directed relationships between nodes, stored in the `edges` table.

`_auto_relate` creates `related`, `same_entity`, `evolution` and `temporal_cluster` edges. `cairn_memory` with `action=link` creates `related`, `contradicts`, `supersedes` or `evolves` edges, and `cairn_store` with `derived_from` creates a `derived_from` edge for lineage.

Edges carry a `weight` (0.0 to 1.0) reflecting relationship strength. `cairn_memory` with `action=traverse` walks the graph with a configurable `max_hops` and an optional minimum weight.

---

## Hook System

Hooks connect Claude Code lifecycle events to Cairn processing.

### Architecture

```
Claude Code hook event
        |
        v
  fast_hook.py (thin dispatcher)
        |
        v (Unix domain socket)
  hook_server/ (daemon)
        |
        v
  bridge/ and sqlite_store/
```

- **Dispatch**: `fast_hook.py` talks to the daemon over a Unix domain socket (TCP loopback on Windows). If the daemon is unavailable it falls back to running the handler directly.
- **Fail-open**: if a hook errors, it logs and lets the agent's work continue.

### Hook Handlers

The registration is `src/cairn/data/hooks-core.json`.

| Event | Matcher | Hook | Purpose |
|-------|---------|------|---------|
| `SessionStart` | all | `session_start` | Opens the session with a briefing of recent context |
| `UserPromptSubmit` | all | `auto_capture`, `surface_prompt` | Captures decisions and preferences from prompts; surfaces memories that match the prompt |
| `PostToolUse` | Edit, Write, NotebookEdit, Bash, Read | `surface_memories` | Surfaces relevant memories; captures failed commands |
| `PostToolUseFailure` | Bash | `surface_error` | Matches the failing command's error against error patterns and lessons |
| `PostToolUse` | ExitPlanMode | `surface_plan` | Surfaces memories that match the approved plan |
| `PreCompact` | all | `pre_compact_capture` | Stores a session digest before compaction |
| `Stop` | all | `assistant_capture`, `session_stop`, `lessons_prompt` | Captures high-value assistant responses (fixes, decisions, lessons) and, once per substantial session, asks the agent to propose edits to the repo's docs |
| `SessionEnd` | all | `session_end` | Stores a final digest and distills the session into a reusable template |

---

## Database Schema

All data lives in a single SQLite database at `~/.cairn/cairn.db`. The schema and its migrations are in `src/cairn/schema.py`.

### Core Tables

```sql
-- Memory storage
CREATE TABLE memories (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id          TEXT UNIQUE NOT NULL,
    content          TEXT NOT NULL,
    metadata         TEXT,              -- JSON blob
    created_at       TEXT NOT NULL,
    last_accessed    TEXT,
    access_count     INTEGER DEFAULT 0,
    ttl_seconds      INTEGER,
    session_id       TEXT,
    event_type       TEXT,
    project          TEXT,
    content_hash     TEXT,              -- dedup
    priority         INTEGER DEFAULT 3, -- 1 (low) to 5 (high)
    referenced_date  TEXT,              -- temporal anchoring
    entity_id        TEXT,              -- entity scope
    agent_type       TEXT,
    canonical_hash   TEXT,
    end_date         TEXT,
    extracted_keywords TEXT,
    retrieval_count  INTEGER DEFAULT 0,
    memory_type      TEXT DEFAULT 'semantic',
    valid_from       TEXT,
    valid_until      TEXT,
    derived_from     TEXT,
    source_uri       TEXT,
    status           TEXT DEFAULT 'active'
);

-- Relationship graph
CREATE TABLE edges (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id   TEXT NOT NULL,
    target_id   TEXT NOT NULL,
    edge_type   TEXT NOT NULL,
    weight      REAL DEFAULT 1.0,
    metadata    TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(source_id, target_id, edge_type)
);

-- Canonical embedding bytes (readable on any SQLite)
CREATE TABLE memory_embeddings (
    memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL
);

-- Vector index (sqlite-vec extension; dimension is CAIRN_EMBEDDING_DIM, default 768)
CREATE VIRTUAL TABLE memories_vec
    USING vec0(embedding float[768] distance_metric=cosine);

-- Full-text search (FTS5)
CREATE VIRTUAL TABLE memories_fts
    USING fts5(content, extracted_keywords, content='memories', content_rowid='id');
```

When the `sqlite-vec` extension cannot load, retrieval falls back to a brute-force scan of `memory_embeddings`.

### Other Tables

`forgetting_log`, `query_log`, `entity_index`, `memory_clusters`, `thompson_arms`, `maintenance_dlq` and `cloud_delete_queue` are created alongside the core tables. Their definitions are in `src/cairn/schema.py`.

### Schema Versioning

The `schema_version` table records the current version. The version the code expects is `SCHEMA_VERSION` in `src/cairn/schema.py`, which also holds the migrations that upgrade older databases.
