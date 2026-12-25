"""CRUD operations mixin for SQLiteStore."""

import functools
import hashlib
import logging
import os
import re
import time as _time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from cairn import json_compat as json
from cairn.exceptions import StorageError
from cairn.project_scope import resolve_project, same_project
from ._types import MemoryResult, _serialize_f32, _canonicalize

logger = logging.getLogger("cairn.sqlite_store")


def _clears_query_cache(write):
    """Clear the query cache after *write* has committed.

    Not before: a query running beside the write would cache the old rows again.
    """
    @functools.wraps(write)
    def wrapper(self, *args, **kwargs):
        try:
            return write(self, *args, **kwargs)
        finally:
            self._invalidate_query_cache()
    return wrapper


# Knowledge types where a near-duplicate NEW memory is a refinement of the old
# one: embedding dedup keeps the new copy and supersedes the old (see store()).
_KNOWLEDGE_DEDUP_TYPES = frozenset({
    "decision", "lesson_learned", "user_preference", "advisor_insight",
})

# ---------------------------------------------------------------------------
# Automatic supersession policy — ONE rule for every path that hides an older
# memory behind a newer one (embedding dedup, post-store temporal supersession).
#
# Supersession removes a memory from retrieval, so a wrong call silently
# deletes knowledge. Similarity alone cannot tell "v2 of the same decision"
# from "another decision in the same repo": on gte-modernbert the MEDIAN
# decision sits at cosine 0.80 to its nearest same-type neighbour, and two
# random memories of one project reach 0.81 at p90. The 2026-11 store audit
# found the old bars (0.75 / 0.80 / 0.88, no project check) had hidden 557
# valid memories; 18 of 20 hand-judged pairs were not contradictions. Among
# same-project pairs at >= 0.90, 10 of 13 were genuine updates (plan ->
# implemented, restated decision, reversal).
#
# So an older memory yields only when ALL hold: it is still active, it is the
# same kind of knowledge (or a preference overriding a decision), it belongs
# to the same entity and the same project, and the embeddings clear the bar
# below. An explicit citation ("CORRECTION to mem-…") supersedes on its own.
# The bar is embedder-specific; re-measure before changing the default model.
# ---------------------------------------------------------------------------
SUPERSEDE_MIN_SIMILARITY = float(os.environ.get("CAIRN_SUPERSEDE_MIN_SIMILARITY", "0.90"))

_SUPERSEDABLE_TYPES = frozenset({
    "decision", "user_preference", "user_fact", "lesson_learned",
    "error_pattern", "advisor_insight",
})
# new type -> older types it may override in addition to its own
_CROSS_TYPE_SUPERSEDE = {"user_preference": frozenset({"decision"})}

# "CORRECTION to mem-…", "supersedes my earlier note (mem-…)", "replaces mem-…".
# Deliberately narrow: "superseded BY mem-…" points the other way, and bare
# "correctly … see mem-…" is not a correction.
_EXPLICIT_SUPERSEDE_RE = re.compile(
    r"\b(?:supersedes?|superseding|replaces|replacing|obsoletes|retracts|"
    r"(?:correction|retraction)\s+(?:to|of|for))\b"
    r"[^\n.;]{0,80}?\b(mem-[0-9a-f]{12})\b",
    re.IGNORECASE,
)
_NEGATION_TAIL_RE = re.compile(r"(?:\bnot|\bnever|n't)\s*$", re.IGNORECASE)


def cited_supersession_targets(content: str) -> List[str]:
    """Memory ids the text explicitly says it supersedes, corrects or replaces."""
    targets: List[str] = []
    for match in _EXPLICIT_SUPERSEDE_RE.finditer(content or ""):
        if _NEGATION_TAIL_RE.search(content[max(0, match.start() - 12):match.start()]):
            continue
        if match.group(1) not in targets:
            targets.append(match.group(1))
    return targets


def _is_active_status(status: Optional[str]) -> bool:
    return (status or "active") == "active"


def may_supersede(new: Dict[str, Any], old: Dict[str, Any], similarity: float) -> bool:
    """The automatic supersession rule. *new* / *old* carry ``event_type``,
    ``project``, ``entity_id``, ``status`` and ``created_at`` (datetime)."""
    from cairn.project_scope import same_project

    if similarity < SUPERSEDE_MIN_SIMILARITY:
        return False
    if not _is_active_status(old.get("status")):
        return False
    new_type, old_type = new.get("event_type") or "", old.get("event_type") or ""
    if new_type not in _SUPERSEDABLE_TYPES:
        return False
    if old_type != new_type and old_type not in _CROSS_TYPE_SUPERSEDE.get(new_type, ()):
        return False
    new_entity, old_entity = new.get("entity_id") or "", old.get("entity_id") or ""
    if new_entity != old_entity:
        return False
    if not same_project(new.get("project"), old.get("project")):
        return False
    new_at, old_at = new.get("created_at"), old.get("created_at")
    return bool(new_at and old_at and old_at < new_at)


# Lifecycle status enum. Anything else (agents pass free text like "complete",
# "verified") normalizes to "active" so rows never silently drop out of
# status-filtered maintenance paths.
_VALID_STATUSES = frozenset({"active", "superseded", "speculative", "archived"})


def _canonical_project(meta: Dict[str, Any]) -> None:
    """Rewrite ``meta["project"]`` to its slug in place (dropped when it names no project).

    Project identity is a slug, never a raw path (:mod:`cairn.project_scope`): a
    path-valued project cannot match slug-scoped retrieval, and worktree paths
    must roll up to their repository. Every write that takes a project
    (``store`` and ``update_node``) goes through here, so no caller can put a
    path in the ``project`` column.
    """
    if meta.get("project"):
        slug = resolve_project(str(meta["project"]))
        if slug:
            meta["project"] = slug
        else:
            meta.pop("project", None)


class StoreMixin:
    """CRUD operations for SQLiteStore — store, get, update, delete, batch."""

    @_clears_query_cache
    def store(
        self,
        content: str,
        session_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        embedding: Optional[List[float]] = None,
        dependencies: Optional[List[str]] = None,
        ttl_seconds: Optional[int] = None,
        graphs: Optional[List[str]] = None,
        skip_inference: bool = False,
        entity_id: Optional[str] = None,
        agent_type: Optional[str] = None,
        derived_from: Optional[str] = None,
        source_uri: Optional[str] = None,
        status: Optional[str] = None,
        sensitivity: Optional[str] = None,
    ) -> str:
        """Store a memory. Returns the node ID."""
        _t0_agency = _time.monotonic()
        self._total_write_count += 1
        if not content:
            raise StorageError("content must be a non-empty string")
        if len(content) > self._MAX_CONTENT_SIZE:
            raise StorageError(
                f"Content size ({len(content):,} bytes) exceeds limit ({self._MAX_CONTENT_SIZE:,} bytes). "
                "Override with CAIRN_MAX_CONTENT_SIZE env var."
            )
        meta = dict(metadata or {})
        # Every memory carries a one-line summary; rendering shows it and the
        # full content is fetched by id (cairn.memory_format).
        from cairn.memory_format import PATH_TYPES, cap_summary, derive_summary, extract_paths, normalize_paths
        _summary = meta.get("summary")
        meta["summary"] = (cap_summary(_summary) if isinstance(_summary, str) and _summary.strip()
                           else derive_summary(content))
        if "paths" in meta:
            meta["paths"] = normalize_paths(meta.get("paths"))
            if not meta["paths"]:
                meta.pop("paths")
        elif meta.get("event_type") in PATH_TYPES:
            # Read the files off the text so the memory surfaces when one of
            # them is opened (hook_server path pass).
            _found = extract_paths(content)
            if _found:
                meta["paths"] = _found
        if sensitivity:
            meta["sensitivity"] = sensitivity
        if session_id:
            meta["session_id"] = session_id
        _canonical_project(meta)

        # Auto-generate embedding if not provided (outside lock — CPU-bound)
        if embedding is None:
            from cairn.embedding import generate_embedding, get_embedding_model_info, is_embedding_degraded, get_active_backend

            embedding = generate_embedding(content)
            # Discard hash-fallback embeddings only when a real backend has been
            # established (degradation from real -> hash). When no backend exists
            # (test/bootstrap), hash embeddings are acceptable — but they MUST be
            # tagged: the model-never-loaded case is exactly how months of
            # memories once got unqueryable hash vectors with no trace. The tag
            # lets reembed_hash_tainted() recover them once the model is back.
            if is_embedding_degraded():
                if get_active_backend() is not None:
                    logger.warning("store: hash-fallback embedding discarded — text search only")
                    embedding = None
                else:
                    meta["_embedding_backend"] = "hash"
                    logger.warning(
                        "store: embedding model unavailable — storing HASH vector "
                        "(semantic search degraded) for: %.60s", content
                    )
            try:
                model_info = get_embedding_model_info()
                meta["_embedding_model"] = model_info["model_name"]
                meta["_embedding_model_version"] = model_info["model_version"]
            except Exception as e:
                logger.debug("Could not attach embedding model info: %s", e)

        content_hash = hashlib.sha256(content.encode()).hexdigest()
        canonical_hash = hashlib.sha256(_canonicalize(content).encode()).hexdigest()

        # Pre-compute embedding dedup outside lock to reduce contention
        # (vec_query is the expensive part; the UPDATE+commit stays inside the lock)
        _vec_dedup_candidate = None
        if embedding and not skip_inference and self._vec_available:
            try:
                similar = self._vec_query(embedding, limit=1)
                if similar:
                    top_rowid, distance = similar[0]
                    similarity = 1.0 - distance
                    if similarity >= self.DEFAULT_EMBEDDING_DEDUP_THRESHOLD:
                        _vec_dedup_candidate = (top_rowid, similarity)
            except Exception as e:
                logger.debug("Embedding dedup pre-check failed: %s", e)

        with self._lock:
            # Capacity check (inside lock — queries shared connection).
            # _MAX_NODES re-reads extension capabilities per access via the
            # property on SQLiteStoreBase. Core never trusts a local license
            # function to unlock the Free cap.
            #
            # ONE COUNT(*) query — the count is reused for both the
            # capacity check and the grandfather computation, so we do not
            # leave two prepared statements in flight on older SQLite.
            #
            # Defensive coercion of the COUNT row: on Python 3.12 + older
            # SQLite (Ubuntu CI 3.40-class), this cursor occasionally
            # yields a None first column even though COUNT(*) cannot
            # legitimately return NULL. Treating the result as 0 fails
            # safe: the capacity check below skips, no write block, and
            # the next store() retries the probe. A latent failure that
            # only surfaced after Sprint 0 (PR #59) unblocked CI past
            # the prior import_from_file stop point.
            self._capacity_warning = None
            base_max = self._MAX_NODES
            if base_max > 0:
                row = self._exec("SELECT COUNT(*) FROM memories").fetchone()
                count = row[0] if row and row[0] is not None else 0
                max_nodes = self._apply_grandfather(base_max, count)
                if count >= max_nodes:
                    raise StorageError(
                        f"Node count ({count:,}) has reached the limit ({max_nodes:,}). "
                        "Run cairn_consolidate to prune, or raise CAIRN_MAX_NODES env var."
                    )
                if count >= int(max_nodes * 0.9):
                    self._capacity_warning = (
                        f"Memory store is at {count:,}/{max_nodes:,} "
                        f"({count*100//max_nodes}% capacity). "
                        "Consider running cairn_consolidate or cairn_compact to free space."
                    )
                    logger.warning(self._capacity_warning)
            # Canonical dedup (#6): catch reformatted duplicates
            canonical_existing = self._exec(
                """SELECT node_id, id FROM memories WHERE canonical_hash = ?
                   AND (ttl_seconds IS NULL
                        OR datetime(created_at, '+' || ttl_seconds || ' seconds') > datetime('now'))
                   LIMIT 1""",
                (canonical_hash,),
            ).fetchone()
            if canonical_existing:
                self._exec(
                    "UPDATE memories SET access_count = access_count + 1 WHERE node_id = ?",
                    (canonical_existing[0],),
                )
                self._commit()
                self.stats.setdefault("dedup_canonical", 0)
                self.stats["dedup_canonical"] += 1
                self._record_timing("write", (_time.monotonic() - _t0_agency) * 1000)
                return canonical_existing[0]

            # Exact-match dedup via content hash (skip expired memories)
            existing = self._exec(
                """SELECT node_id, id FROM memories WHERE content_hash = ?
                   AND (ttl_seconds IS NULL
                        OR datetime(created_at, '+' || ttl_seconds || ' seconds') > datetime('now'))
                   LIMIT 1""",
                (content_hash,),
            ).fetchone()
            if existing:
                self._exec(
                    "UPDATE memories SET access_count = access_count + 1 WHERE node_id = ?", (existing[0],)
                )
                self._commit()
                self.stats.setdefault("dedup_exact", 0)
                self.stats["dedup_exact"] += 1
                self._record_timing("write", (_time.monotonic() - _t0_agency) * 1000)
                return existing[0]

            # Embedding-based dedup (vec_query already done outside lock).
            # A neighbour is only a duplicate of THIS memory when it is the
            # same kind of row in the same scope: a task_completion must never
            # be folded into another project's decision. Episodic repeats keep
            # the existing row (a repeat of the same completed task adds
            # nothing). Knowledge types always keep the NEW memory — whether
            # the older one yields is decided after insert by the single
            # supersession policy (may_supersede), not here.
            if _vec_dedup_candidate:
                try:
                    top_rowid, _similarity = _vec_dedup_candidate
                    row = self._exec(
                        "SELECT node_id, event_type, project, entity_id, status "
                        "FROM memories WHERE id = ?", (top_rowid,)
                    ).fetchone()
                    _new_etype = meta.get("event_type") or meta.get("type")
                    if (
                        row
                        and _new_etype not in _KNOWLEDGE_DEDUP_TYPES
                        and row[1] == _new_etype
                        and _is_active_status(row[4])
                        and (row[3] or "") == (entity_id or meta.get("entity_id") or "")
                        and same_project(row[2], meta.get("project") or os.getcwd())
                    ):
                        self._exec(
                            "UPDATE memories SET access_count = access_count + 1 WHERE id = ?", (top_rowid,)
                        )
                        self._commit()
                        self.stats["embedding_dedup_skips"] += 1
                        self._record_timing("write", (_time.monotonic() - _t0_agency) * 1000)
                        return row[0]
                except Exception as e:
                    logger.debug("Embedding dedup check failed: %s", e)

            # Generate node ID
            node_id = f"mem-{uuid.uuid4().hex[:12]}"

            event_type = meta.get("event_type") or meta.get("type")
            # Unscoped callers fall back to the process cwd's repository; a
            # daemon's cwd ("/") is not a project and stores NULL.
            project = meta.get("project") or resolve_project(os.getcwd()) or None
            now = datetime.now(timezone.utc).isoformat()

            # Determine priority from metadata or event type default
            priority = meta.get("priority") or self._DEFAULT_PRIORITY.get(event_type, 3)
            referenced_date = meta.get("referenced_date")

            # Wire entity_id from metadata if not passed directly
            effective_entity_id = entity_id or meta.get("entity_id")

            # Wire agent_type from metadata if not passed directly
            effective_agent_type = agent_type or meta.get("agent_type")

            # P5: Extract keywords for enhanced BM25 retrieval
            extracted_keywords = self._extract_keywords(content)

            # Classify memory type from event_type
            memory_type = self._MEMORY_TYPE_MAP.get(event_type, "semantic")
            meta["memory_type"] = memory_type

            # Bi-temporal: valid_from defaults to referenced_date or created_at
            valid_from = referenced_date or now

            # Context graph: wire derived_from, source_uri, status from params or metadata
            effective_derived_from = derived_from or meta.get("derived_from")
            effective_source_uri = source_uri or meta.get("source_uri")
            effective_status = status or meta.get("status") or "active"
            if effective_status not in _VALID_STATUSES:
                # Agents pass free-text statuses ("complete", "verified", …);
                # anything outside the enum silently vanishes from lifecycle
                # filters like discover_connections. Normalize.
                logger.debug("store: normalizing stray status %r -> 'active'", effective_status)
                effective_status = "active"

            _insert_cur = self._exec(
                """INSERT INTO memories
                   (node_id, content, metadata, created_at, access_count,
                    ttl_seconds, session_id, event_type, project, content_hash,
                    priority, referenced_date, entity_id, agent_type, canonical_hash,
                    extracted_keywords, memory_type, valid_from,
                    derived_from, source_uri, status)
                   VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    node_id,
                    content,
                    json.dumps(meta),
                    now,
                    ttl_seconds,
                    session_id,
                    event_type,
                    project,
                    content_hash,
                    priority,
                    referenced_date,
                    effective_entity_id,
                    effective_agent_type,
                    canonical_hash,
                    extracted_keywords,
                    memory_type,
                    valid_from,
                    effective_derived_from,
                    effective_source_uri,
                    effective_status,
                ),
            )

            # Get the rowid for the vec table — use cursor.lastrowid to avoid a
            # SELECT race condition under concurrent writes (WAL mode + Waitress
            # multi-thread): the follow-up SELECT could return None if another
            # thread's transaction hasn't been seen yet by this connection.
            rowid = _insert_cur.lastrowid

            # Persist the embedding (canonical side table + vec0 index)
            if embedding:
                try:
                    self._embedding_upsert(rowid, _serialize_f32(embedding))
                except Exception as e:
                    logger.debug(f"Embedding insert failed: {e}")

            # Add causal edges if dependencies provided
            if dependencies:
                for dep_id in dependencies:
                    self._exec(
                        """INSERT INTO edges (source_id, target_id, edge_type, created_at)
                           VALUES (?, ?, 'causal', ?)""",
                        (node_id, dep_id, now),
                    )

            # Add derived_from edge if lineage is specified
            if effective_derived_from:
                self._exec(
                    """INSERT OR IGNORE INTO edges (source_id, target_id, edge_type, created_at)
                       VALUES (?, ?, 'derived_from', ?)""",
                    (node_id, effective_derived_from, now),
                )

            self._commit()
            self.stats["stores"] += 1
            self._writes_since_consolidation += 1

        # Explicit supersession: a memory that names what it corrects or
        # replaces ("CORRECTION to mem-…") supersedes exactly that memory.
        if not skip_inference:
            try:
                self._supersede_cited(node_id, content)
            except Exception as e:
                logger.debug("Explicit supersession failed (non-blocking): %s", e)

        # Post-store: supersession policy + contradiction detection (outside
        # lock — CPU-bound). Annotates both sides of a contradiction.
        if not skip_inference and embedding and self._vec_available:
            try:
                self._last_contradiction_results = self._check_contradictions(
                    node_id, content, embedding
                )
            except Exception as e:
                logger.debug("Contradiction check failed (non-blocking): %s", e)

        self._record_timing("write", (_time.monotonic() - _t0_agency) * 1000)
        return node_id

    def get_last_contradiction_results(self) -> list:
        """Return contradiction results from the most recent store() call. Consume-once."""
        results = self._last_contradiction_results
        self._last_contradiction_results = []
        return results

    def get_node(self, node_id: str, track_access: bool = True) -> Optional[MemoryResult]:
        """Get a node by ID.

        Args:
            node_id: The memory node ID to retrieve.
            track_access: If True (default), increment access_count and
                update last_accessed. Pass False for internal lookups
                (e.g. contradiction checks, validation) to avoid
                inflating access counts.
        """
        with self._lock:
            row = self._exec(
                """SELECT node_id, content, metadata, created_at, access_count,
                          last_accessed, ttl_seconds
                   FROM memories WHERE node_id = ?""",
                (node_id,),
            ).fetchone()
            if not row:
                return None

            if track_access:
                # Update access tracking
                now = datetime.now(timezone.utc).isoformat()
                self._exec(
                    "UPDATE memories SET access_count = access_count + 1, last_accessed = ? WHERE node_id = ?",
                    (now, node_id),
                )
                self._commit()

            return self._row_to_result(row)

    def get_node_by_prefix(
        self, node_prefix: str, track_access: bool = True
    ) -> "tuple[Optional[MemoryResult], List[str]]":
        """Resolve a full node id OR a unique id prefix to a node.

        Surfacing blocks and context packets print truncated id prefixes
        (8 and 12 chars); this is the hydration path that resolves them.

        Returns ``(node, [])`` on a unique hit, ``(None, [])`` when nothing
        matches (or the prefix is shorter than 4 chars), and
        ``(None, candidate_ids)`` (capped at 10) when the prefix is
        ambiguous. Access tracking happens only on the unique hit, via
        :meth:`get_node`.
        """
        node_prefix = (node_prefix or "").strip()
        if len(node_prefix) < 4:
            return None, []

        # Exact match wins outright — delegate so access tracking stays in
        # one place.
        node = self.get_node(node_prefix, track_access=track_access)
        if node is not None:
            return node, []

        escaped = (node_prefix.replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
        with self._lock:
            rows = self._exec(
                "SELECT node_id FROM memories WHERE node_id LIKE ? ESCAPE '\\' LIMIT 11",
                (escaped + "%",),
            ).fetchall()
        if not rows:
            return None, []
        if len(rows) == 1:
            return self.get_node(rows[0][0], track_access=track_access), []
        return None, [r[0] for r in rows[:10]]

    @_clears_query_cache
    def delete_node(self, node_id: str) -> bool:
        """Delete a node and its edges, and the original text of a shortened one."""
        with self._lock:
            # Get rowid + content + event_type for audit log before deletion
            row = self._exec(
                "SELECT id, content, metadata FROM memories WHERE node_id = ?", (node_id,)
            ).fetchone()
            if not row:
                return False

            rowid = row[0]
            content = row[1] or ""
            meta = json.loads(row[2]) if row[2] else {}
            event_type = meta.get("event_type", "")

            # Log to forgetting audit trail before deleting
            self._log_forgetting(node_id, content, event_type, "user_deleted")
            self._queue_cloud_delete(rowid)

            for original, in self._exec(
                "SELECT node_id FROM memories WHERE status = 'archived' AND CASE WHEN json_valid(metadata) "
                "THEN json_extract(metadata, '$.original_of') END = ?", (node_id,)
            ).fetchall():
                self.delete_node(original)

            self._exec("DELETE FROM memories WHERE node_id = ?", (node_id,))
            self._exec("DELETE FROM edges WHERE source_id = ? OR target_id = ?", (node_id, node_id))

            if self._vec_available:
                try:
                    self._exec("DELETE FROM memories_vec WHERE rowid = ?", (rowid,))
                except Exception as e:
                    logger.debug("Failed to delete vec embedding rowid=%s: %s", rowid, e)

            self._commit()
        return True

    # These small reads MUST hold self._lock: a concurrent writer's
    # commit/rollback on the shared connection resets in-flight cursors, and a
    # statement reset between step and column extraction yields a NULL row —
    # COUNT(*) observably returned (None,) under thread contention (executor
    # workers + auto-relate threads share one connection).
    def node_count(self) -> int:
        """Return total number of memories."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return row[0] if row else 0

    def edge_count(self) -> int:
        """Return total number of edges."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM edges").fetchone()
        return row[0] if row else 0

    def get_last_capture_time(self) -> Optional[str]:
        """Return ISO timestamp of the most recent memory, or None."""
        with self._lock:
            row = self._conn.execute("SELECT created_at FROM memories ORDER BY created_at DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def get_session_event_counts(self, session_id: str) -> Dict[str, int]:
        """Count memories by event_type for a given session."""
        rows = self._conn.execute(
            "SELECT event_type, COUNT(*) "
            "FROM memories WHERE session_id = ? AND event_type IS NOT NULL "
            "GROUP BY event_type",
            (session_id,),
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}

    @_clears_query_cache
    def update_node(
        self,
        node_id: str,
        content: Optional[str] = None,
        metadata: Optional[Dict] = None,
        access_count: Optional[int] = None,
    ) -> bool:
        """Update fields on an existing node."""
        sets = []
        params = []
        new_embedding = None
        if content is not None:
            sets.append("content = ?")
            params.append(content)
            sets.append("content_hash = ?")
            params.append(hashlib.sha256(content.encode()).hexdigest())
            sets.append("canonical_hash = ?")
            params.append(hashlib.sha256(_canonicalize(content).encode()).hexdigest())
            # Re-embed to keep vec table in sync (CPU-bound, done outside lock)
            if self._vec_available:
                try:
                    from cairn.embedding import generate_embedding, get_active_backend, is_embedding_degraded

                    new_embedding = generate_embedding(content)
                    if is_embedding_degraded() and get_active_backend() is not None:
                        new_embedding = None  # Hash fallback from real backend — don't store
                except Exception as e:
                    logger.debug("update_node: re-embed failed: %s", e)
        if metadata is not None:
            # The caller's metadata may still hold the raw path it was given
            # (auto_capture rewrites a row with the metadata it passed to store()).
            metadata = dict(metadata)
            project_given = bool(metadata.get("project"))
            _canonical_project(metadata)
            sets.append("metadata = ?")
            params.append(json.dumps(metadata))
            # Update denormalized columns
            sets.append("event_type = ?")
            params.append(metadata.get("event_type") or metadata.get("type"))
            sets.append("session_id = ?")
            params.append(metadata.get("session_id"))
            # Only a project the caller passes changes the column: a row that took
            # the working directory's project in store() has none in its metadata.
            if project_given:
                sets.append("project = ?")
                params.append(metadata.get("project"))
        if access_count is not None:
            sets.append("access_count = ?")
            params.append(access_count)

        if not sets:
            return False

        with self._lock:
            params.append(node_id)
            self._exec(f"UPDATE memories SET {', '.join(sets)} WHERE node_id = ?", params)
            # Update the stored embedding if content changed
            if new_embedding is not None:
                row = self._exec("SELECT id FROM memories WHERE node_id = ?", (node_id,)).fetchone()
                if row:
                    try:
                        self._embedding_upsert(row[0], _serialize_f32(new_embedding))
                    except Exception as e:
                        logger.debug("update_node: embedding update failed: %s", e)
            self._commit()
        return True

    # ------------------------------------------------------------------
    # Batch operations
    # ------------------------------------------------------------------

    def batch_store(self, items: List[Dict[str, Any]]) -> List[str]:
        """Store multiple memories efficiently."""
        if not items:
            return []

        # Batch-generate embeddings for items without them
        items_needing = [(i, item) for i, item in enumerate(items) if item.get("embedding") is None]
        if items_needing:
            try:
                from cairn.embedding import generate_embeddings_batch, get_active_backend

                texts = [item["content"] for _, item in items_needing]
                embeddings = generate_embeddings_batch(texts)
                backend = get_active_backend()
                if backend is not None:
                    # Real ML embeddings — store in vec table
                    for (idx, item), emb in zip(items_needing, embeddings):
                        item["embedding"] = emb
                else:
                    # Hash fallback — do NOT store in vec table (incompatible with ML embeddings)
                    logger.warning(
                        f"batch_store: skipping {len(texts)} embeddings (hash fallback — "
                        f"would corrupt vector search). Memories will be findable via text search only."
                    )
            except Exception as e:
                logger.warning(f"batch_store: embedding generation failed: {e}")

        ids = []
        # Hold the lock for the entire batch to avoid per-item lock
        # acquisition overhead (RLock allows store() to re-enter).
        with self._lock:
            for item in items:
                node_id = self.store(
                    content=item["content"],
                    session_id=item.get("session_id"),
                    metadata=item.get("metadata"),
                    embedding=item.get("embedding"),
                    dependencies=item.get("dependencies"),
                    ttl_seconds=item.get("ttl_seconds"),
                )
                ids.append(node_id)
        # Single cache invalidation after all inserts
        self._invalidate_query_cache()

        return ids

    def _supersession_info(self, node_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """The fields may_supersede() judges, keyed by node id."""
        if not node_ids:
            return {}
        placeholders = ",".join("?" * len(node_ids))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT node_id, event_type, created_at, project, entity_id, status "
                f"FROM memories WHERE node_id IN ({placeholders})",
                list(node_ids),
            ).fetchall()
        return {
            r[0]: {
                "event_type": r[1], "created_at": self._parse_dt(r[2]),
                "project": r[3], "entity_id": r[4], "status": r[5],
            }
            for r in rows
        }

    def _supersede_cited(self, new_node_id: str, content: str) -> int:
        """Supersede the memories *content* explicitly corrects or replaces.

        Only active memories of the same entity yield; a citation cannot reach
        across entities or re-supersede a row that is already hidden.
        """
        targets = [t for t in cited_supersession_targets(content) if t != new_node_id]
        if not targets:
            return 0
        info = self._supersession_info([new_node_id, *targets])
        new_info = info.get(new_node_id)
        if not new_info:
            return 0
        count = 0
        for target in targets:
            old = info.get(target)
            if not old or not _is_active_status(old["status"]):
                continue
            if (old["entity_id"] or "") != (new_info["entity_id"] or ""):
                continue
            if self.mark_superseded(target, superseded_by=new_node_id):
                count += 1
                logger.info("Supersession: %s superseded by %s (explicit citation)",
                            target, new_node_id)
        if count:
            self.stats["explicit_supersessions"] = self.stats.get("explicit_supersessions", 0) + count
        return count

    @_clears_query_cache
    def mark_superseded(self, node_id: str, superseded_by: str) -> bool:
        """Mark a memory as superseded by a newer memory.

        Sets metadata.superseded=True and metadata.superseded_by on the target,
        and invalidates the query cache.

        Returns True if the node was found and updated.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT metadata, content, event_type FROM memories WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if not row:
                return False
            meta = json.loads(row[0]) if row[0] else {}
            meta["superseded"] = True
            meta["superseded_by"] = superseded_by
            meta["superseded_at"] = datetime.now(timezone.utc).isoformat()
            self._conn.execute(
                "UPDATE memories SET metadata = ? WHERE node_id = ?",
                (json.dumps(meta), node_id),
            )
            # Bi-temporal: set valid_until when superseding
            now_str = meta["superseded_at"]
            self._conn.execute(
                "UPDATE memories SET valid_until = ?, status = 'superseded' WHERE node_id = ?",
                (now_str, node_id),
            )
            self._log_forgetting(
                node_id, row[1] or "", row[2] or "",
                "ingest_superseded", {"superseded_by": superseded_by},
            )
            self._commit()
        # Graph-traversable lineage (fork): a `supersedes` edge (new -> old) so
        # plan chains v1 <- v2 <- v3 can be walked in both directions instead of
        # living only in the scalar metadata.superseded_by field.
        self.add_edge(superseded_by, node_id, edge_type="supersedes")
        return True

    # ------------------------------------------------------------------
    # Contradiction detection
    # ------------------------------------------------------------------

    _CONTRADICTION_CANDIDATE_LIMIT = 10
    _CONTRADICTION_CONFIDENCE_THRESHOLD = 0.4
    _CONTRADICTION_MAX_CHARS = 400
    def _check_contradictions(
        self, new_node_id: str, new_content: str, embedding: List[float]
    ) -> list:
        """Check if the newly stored memory contradicts existing ones.

        First applies the supersession policy (:func:`may_supersede`): an
        older active memory of the same kind, entity and project whose
        embedding clears ``SUPERSEDE_MIN_SIMILARITY`` is marked superseded.

        Then runs contradiction detection heuristics on remaining candidates
        and annotates metadata on both sides.
        Never raises — all errors are logged and swallowed.

        Returns:
            List of dicts with keys: node_id, confidence, reason, content_preview.
            Empty list if no contradictions found.
        """
        from cairn.contradictions import detect_contradictions

        # Find similar existing memories (exclude the one we just stored)
        similar = self._vec_query(embedding, limit=self._CONTRADICTION_CANDIDATE_LIMIT + 1)
        if not similar:
            return []

        candidate_ids = []
        candidate_contents = []
        candidate_similarities = []
        # Batch fetch all candidate metadata instead of N individual SELECTs
        rowids = [rowid for rowid, _ in similar]
        distances = {rowid: distance for rowid, distance in similar}
        if rowids:
            placeholders = ",".join("?" * len(rowids))
            rows = self._conn.execute(
                f"SELECT id, node_id, content FROM memories WHERE id IN ({placeholders})",
                rowids,
            ).fetchall()
            row_map = {r[0]: (r[1], r[2]) for r in rows}
            for rowid in rowids:
                if rowid not in row_map:
                    continue
                node_id_val, content_val = row_map[rowid]
                if node_id_val == new_node_id:
                    continue
                candidate_ids.append(node_id_val)
                candidate_contents.append(content_val)
                candidate_similarities.append(1.0 - distances[rowid])

        if not candidate_contents:
            return []

        # --- Supersession (runs before contradiction detection) ---
        # One rule for every automatic path: see may_supersede().
        superseded_indices: set = set()
        new_info = self._supersession_info([new_node_id]).get(new_node_id)
        if new_info and new_info["event_type"] in _SUPERSEDABLE_TYPES:
            cand_info = self._supersession_info(candidate_ids)
            for i, cand_id in enumerate(candidate_ids):
                info = cand_info.get(cand_id)
                if not info or not may_supersede(new_info, info, candidate_similarities[i]):
                    continue
                self.mark_superseded(cand_id, new_node_id)
                superseded_indices.add(i)
                logger.info(
                    "Supersession: %s superseded by %s (type=%s, similarity=%.3f)",
                    cand_id, new_node_id, new_info["event_type"], candidate_similarities[i],
                )

            if superseded_indices:
                self.stats.setdefault("temporal_supersessions", 0)
                self.stats["temporal_supersessions"] += len(superseded_indices)

        # Remove superseded candidates before contradiction detection
        if superseded_indices:
            candidate_ids = [
                v for i, v in enumerate(candidate_ids) if i not in superseded_indices
            ]
            candidate_contents = [
                v for i, v in enumerate(candidate_contents) if i not in superseded_indices
            ]

        # The contradiction heuristics (negations, antonym pairs, "now"/"was")
        # were written for one-line statements. In a paragraph of engineering
        # notes those words are everywhere: on a real store 675 of 679 recorded
        # contradictions involved a long memory and none of 8 sampled were
        # real — yet each drops a memory from surfaced packets and adds a
        # warning to the agent's context. Only short statements are judged.
        if len(new_content) > self._CONTRADICTION_MAX_CHARS:
            return []
        _short = [
            i for i, text in enumerate(candidate_contents)
            if len(text or "") <= self._CONTRADICTION_MAX_CHARS
        ]
        candidate_ids = [candidate_ids[i] for i in _short]
        candidate_contents = [candidate_contents[i] for i in _short]

        if not candidate_contents:
            return []

        results = detect_contradictions(
            new_content,
            candidate_contents,
            contradiction_threshold=self._CONTRADICTION_CONFIDENCE_THRESHOLD,
        )

        if not results:
            return []

        with self._lock:
            for r in results:
                old_node_id = candidate_ids[r.candidate_index]

                # Annotate the NEW memory: what it contradicts
                new_row = self._conn.execute(
                    "SELECT metadata FROM memories WHERE node_id = ?",
                    (new_node_id,),
                ).fetchone()
                if new_row:
                    new_meta = json.loads(new_row[0]) if new_row[0] else {}
                    contradicts = new_meta.get("contradicts", [])
                    contradicts.append({
                        "node_id": old_node_id,
                        "confidence": r.confidence,
                        "reason": r.reason,
                    })
                    new_meta["contradicts"] = contradicts
                    self._conn.execute(
                        "UPDATE memories SET metadata = ? WHERE node_id = ?",
                        (json.dumps(new_meta), new_node_id),
                    )

                # Annotate the OLD memory: mark as potentially superseded
                old_row = self._conn.execute(
                    "SELECT metadata FROM memories WHERE node_id = ?",
                    (old_node_id,),
                ).fetchone()
                if old_row:
                    old_meta = json.loads(old_row[0]) if old_row[0] else {}
                    contradicted_by = old_meta.get("contradicted_by", [])
                    contradicted_by.append({
                        "node_id": new_node_id,
                        "confidence": r.confidence,
                        "reason": r.reason,
                    })
                    old_meta["contradicted_by"] = contradicted_by
                    self._conn.execute(
                        "UPDATE memories SET metadata = ? WHERE node_id = ?",
                        (json.dumps(old_meta), old_node_id),
                    )

                # Add a "contradicts" edge between the two memories
                now = datetime.now(timezone.utc).isoformat()
                self._conn.execute(
                    """INSERT OR IGNORE INTO edges
                       (source_id, target_id, edge_type, weight, created_at)
                       VALUES (?, ?, 'contradicts', ?, ?)""",
                    (new_node_id, old_node_id, r.confidence, now),
                )

            self._commit()

        self.stats.setdefault("contradictions_found", 0)
        self.stats["contradictions_found"] += len(results)
        logger.info(
            "Contradiction check: %d contradiction(s) found for %s",
            len(results), new_node_id,
        )

        # Build surfaced results for caller visibility
        surfaced = []
        for r in results:
            old_nid = candidate_ids[r.candidate_index]
            surfaced.append({
                "node_id": old_nid,
                "confidence": round(r.confidence, 3),
                "reason": r.reason,
                "content_preview": candidate_contents[r.candidate_index][:80],
            })
        self._last_contradiction_results = surfaced
        return surfaced
