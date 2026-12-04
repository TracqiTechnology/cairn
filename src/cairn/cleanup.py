"""Archive memories that automatic capture wrote but nobody needs, and give
older memories a summary.

``plan_cleanup`` reads only. ``apply_cleanup`` sets ``status='archived'``
(queries and surfacing skip archived rows), logs each one to
``forgetting_log`` with reason ``cleanup:<rule>``, and writes a derived
``metadata.summary`` where one is missing. Nothing is deleted; an archived
row can be restored by setting its status back to 'active'.
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Any, Callable, Dict, List, Tuple

from cairn.memory_format import PATH_TYPES, derive_summary, extract_paths


def _tags(meta: dict) -> List[str]:
    tags = meta.get("tags") or []
    return [str(t) for t in tags] if isinstance(tags, list) else []


# (reason, predicate(content, event_type, metadata)) — first match wins.
_RULES: List[Tuple[str, Callable[[str, str, dict], bool]]] = [
    # "Cross-cutting pattern: N connections discovered between X and Y".
    ("connection-insight", lambda c, e, m: m.get("source") == "discover_connections"),
    # LLM restatements of other memories ("[gemini-consolidation] ...").
    ("llm-consolidation", lambda c, e, m: (
        any(t.endswith("-consolidation") for t in _tags(m))
        or (c.startswith("[") and "-consolidation]" in c[:40]))),
    # Whole-session digests: what was done, which git and the PRs hold.
    ("session-digest", lambda c, e, m: e == "session_summary"),
    # Speculation by background LLM agents ("[gemini-agent:knowledge-gap-hunter] ...").
    ("llm-agent", lambda c, e, m: "gemini-agent" in _tags(m) or c.startswith("[gemini-agent:")),
    # Tool-failure counters ("Anti-pattern: Edit failed 6 consecutive times").
    ("auto-procedural", lambda c, e, m: m.get("source") == "auto_procedural"),
    # Sentences regex-matched out of the assistant's replies.
    ("prose-capture", lambda c, e, m: m.get("source") == "assistant_capture_hook"),
    # Records of what a session or pipeline did ("Coroner RCA completed for",
    # "PR #751 shipped"). Half the four-month store; git and the PRs hold them.
    ("task-narrative", lambda c, e, m: e == "task_completion"),
]


def _active_rows(db) -> list:
    return db._conn.execute(
        """SELECT node_id, content, COALESCE(event_type, ''), metadata FROM memories
           WHERE status IS NULL OR status = 'active'"""
    ).fetchall()


def archive_reason(content: str, event_type: str, meta: dict) -> str:
    """The cleanup rule *content* falls under, or "" when it is knowledge."""
    return next((r for r, match in _RULES if match(content or "", event_type or "", meta or {})), "")


def plan_cleanup(db) -> Dict[str, Any]:
    """What ``apply_cleanup`` would change. Reads only."""
    archive: List[Tuple[str, str]] = []
    summaries: List[str] = []
    paths: List[Tuple[str, List[str]]] = []
    for node_id, content, event_type, meta_json in _active_rows(db):
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except ValueError:
            meta = {}
        content = content or ""
        event_type = event_type or meta.get("event_type") or ""
        reason = next((r for r, match in _RULES if match(content, event_type, meta)), None)
        if reason:
            archive.append((node_id, reason))
            continue
        if not (isinstance(meta.get("summary"), str) and meta["summary"].strip()):
            summaries.append(node_id)
        if event_type in PATH_TYPES and not meta.get("paths"):
            found = extract_paths(content)
            if found:
                paths.append((node_id, found))
    return {"archive": archive, "summaries": summaries, "paths": paths}


def apply_cleanup(db, plan: Dict[str, Any]) -> Dict[str, int]:
    """Archive and backfill per *plan*. Returns counts per rule plus
    ``summaries``."""
    counts: Counter = Counter()
    with db._lock:
        for node_id, reason in plan["archive"]:
            row = db._conn.execute(
                "SELECT content, event_type FROM memories WHERE node_id = ?", (node_id,)
            ).fetchone()
            if not row:
                continue
            db._conn.execute("UPDATE memories SET status = 'archived' WHERE node_id = ?", (node_id,))
            db._log_forgetting(node_id, row[0], row[1] or "", f"cleanup:{reason}")
            counts[reason] += 1
        counts["summaries"] = 0
        for node_id in plan["summaries"]:
            row = db._conn.execute(
                "SELECT content, metadata FROM memories WHERE node_id = ?", (node_id,)
            ).fetchone()
            if not row:
                continue
            try:
                meta = json.loads(row[1]) if row[1] else {}
            except ValueError:
                meta = {}
            meta["summary"] = derive_summary(row[0] or "")
            db._conn.execute("UPDATE memories SET metadata = ? WHERE node_id = ?",
                             (json.dumps(meta), node_id))
            counts["summaries"] += 1
        counts["paths"] = 0
        for node_id, found in plan.get("paths", []):
            row = db._conn.execute("SELECT metadata FROM memories WHERE node_id = ?", (node_id,)).fetchone()
            if not row:
                continue
            try:
                meta = json.loads(row[0]) if row[0] else {}
            except ValueError:
                meta = {}
            meta["paths"] = found
            db._conn.execute("UPDATE memories SET metadata = ? WHERE node_id = ?",
                             (json.dumps(meta), node_id))
            counts["paths"] += 1
        db._commit()
    return dict(counts)
