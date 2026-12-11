"""Re-key memories whose ``project`` is a filesystem path to the project slug.

Project identity is a slug (:mod:`cairn.project_scope`), but until
``SQLiteStore.update_node`` resolved it, a decision or lesson stored through
``cairn_store(project="/path/to/checkout")`` was rewritten by
``auto_capture`` with the raw path in its ``project`` column and
``metadata.project``. Scoped queries match the slug, so those memories (mostly
operator rulings) matched no scope.

``plan_rekey`` reads only. ``apply_rekey`` rewrites the two fields in one
transaction and touches nothing else: the full-text index covers ``content``
and ``extracted_keywords`` only, and embeddings carry no project, so there is
no derived copy to refresh. Idempotent: a re-keyed row is no longer path-valued.
A path that resolves to no project (the filesystem root, the home directory)
becomes NULL.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from cairn.project_scope import is_path_like, resolve_project


def _is_path(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and is_path_like(value.strip())


def _load(raw: Optional[str]) -> Dict[str, Any]:
    try:
        meta = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return meta if isinstance(meta, dict) else {}


_Change = Tuple[str, Optional[str], Optional[str], Optional[str]]


def _rekey_row(project: Optional[str], metadata: Optional[str]) -> Optional[_Change]:
    """What to write for one row, or ``None`` when neither field is a path.

    Returns ``(old, new, new_column, new_metadata)``: the path being replaced and
    its slug (``None`` when it names no project), then the values for the
    ``project`` column and the ``metadata`` JSON.
    """
    meta = _load(metadata)
    old_meta = meta.get("project")
    column_path, meta_path = _is_path(project), _is_path(old_meta)
    if not (column_path or meta_path):
        return None
    new_column = (resolve_project(project) or None) if column_path else project
    new_metadata = metadata
    if meta_path:
        slug = resolve_project(old_meta)
        if slug:
            meta["project"] = slug
        else:
            meta.pop("project", None)
        new_metadata = json.dumps(meta)
    if column_path:
        return project, new_column, new_column, new_metadata
    return old_meta, meta.get("project"), new_column, new_metadata


def plan_rekey(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Every memory with a path-valued ``project`` (column or metadata). Reads only."""
    rows = conn.execute(
        "SELECT node_id, COALESCE(event_type, ''), COALESCE(created_at, ''), project, metadata "
        "FROM memories "
        "WHERE (project IS NOT NULL AND project != '') "
        "OR (json_valid(metadata) AND json_extract(metadata, '$.project') IS NOT NULL) "
        "ORDER BY created_at, id"
    ).fetchall()
    plan: List[Dict[str, Any]] = []
    for node_id, event_type, created_at, project, metadata in rows:
        change = _rekey_row(project, metadata)
        if change is None:
            continue
        old, new, _, _ = change
        plan.append({"node_id": node_id, "event_type": event_type, "created_at": created_at,
                     "old": old, "new": new})
    return plan


def apply_rekey(conn: sqlite3.Connection, plan: List[Dict[str, Any]]) -> int:
    """Rewrite the rows in *plan* in one transaction; returns how many changed.

    Each row is re-read inside the transaction, so a write made between the plan
    and the apply (a running daemon's) is not overwritten with stale metadata.
    """
    if not plan:
        return 0
    previous = conn.isolation_level
    conn.isolation_level = None  # explicit transaction below
    changed = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for item in plan:
                row = conn.execute(
                    "SELECT project, metadata FROM memories WHERE node_id = ?", (item["node_id"],)
                ).fetchone()
                change = _rekey_row(*row) if row else None
                if change is None:
                    continue
                _, _, new_column, new_metadata = change
                conn.execute("UPDATE memories SET project = ?, metadata = ? WHERE node_id = ?",
                             (new_column, new_metadata, item["node_id"]))
                changed += 1
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = previous
    return changed
