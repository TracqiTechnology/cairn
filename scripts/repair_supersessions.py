#!/usr/bin/env python3
"""Re-adjudicate automatic supersessions under the current policy.

Before 2.3.0 three code paths superseded any same-type neighbour at cosine
>= 0.75-0.88 with no project check, hiding valid memories from retrieval
(557 on the store this was written against). Nothing was deleted: a
superseded row keeps its content and records who superseded it. This script
re-judges every such pair with ``sqlite_store._store.may_supersede`` — the
rule the store applies today — and restores the rows that rule would not have
hidden.

A row STAYS superseded when any memory recorded as superseding it

* satisfies ``may_supersede`` (same kind, entity and project, older, cosine
  >= SUPERSEDE_MIN_SIMILARITY), or
* explicitly cites it ("CORRECTION to mem-…"), or
* superseded it manually (``superseded_by`` = "manual: …").

Rows whose superseder no longer exists cannot be judged and are left alone.

    python scripts/repair_supersessions.py              # dry run, live store
    python scripts/repair_supersessions.py --since 2026-07-23 --apply
    python scripts/repair_supersessions.py --db /path/to/copy.db --apply

Take a backup first (``cairn backup``); ``--apply`` also records every
restored row in ``forgetting_log`` with reason ``supersession_reverted``.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import struct
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _default_db() -> Path:
    home = Path(os.environ.get("CAIRN_HOME", str(Path.home() / ".cairn")))
    return home / "cairn.db"


def _parse_dt(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _cosine(a: bytes, b: bytes) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    n = len(a) // 4
    va, vb = struct.unpack(f"{n}f", a), struct.unpack(f"{n}f", b)
    dot = sum(x * y for x, y in zip(va, vb))
    na = sum(x * x for x in va) ** 0.5
    nb = sum(y * y for y in vb) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def plan(conn: sqlite3.Connection, since: str = "") -> dict:
    """Decide, per superseded row, whether today's policy would have hidden it.

    *since* (ISO date) limits the review to rows superseded on or after it —
    e.g. the day the embedding model changed and the old bars stopped fitting.
    """
    from cairn.sqlite_store._store import cited_supersession_targets, may_supersede

    rows = {
        r[0]: {
            "node_id": r[0], "event_type": r[1], "project": r[2], "entity_id": r[3],
            "status": r[4], "created_at": _parse_dt(r[5]), "content": r[6],
            "metadata": json.loads(r[7]) if r[7] else {}, "rowid": r[8],
        }
        for r in conn.execute(
            "SELECT node_id, event_type, project, entity_id, status, created_at, "
            "content, metadata, id FROM memories"
        )
    }
    embeddings = dict(conn.execute(
        "SELECT m.node_id, e.embedding FROM memory_embeddings e JOIN memories m ON m.id = e.memory_id"
    ))

    # Every memory ever recorded as superseding each row: the live pointer plus the audit log.
    superseders = defaultdict(set)
    for node_id, row in rows.items():
        by = row["metadata"].get("superseded_by")
        if row["status"] == "superseded" and by:
            superseders[node_id].add(by)
    for node_id, meta in conn.execute(
        "SELECT node_id, metadata FROM forgetting_log WHERE reason = 'ingest_superseded'"
    ):
        try:
            by = (json.loads(meta) if meta else {}).get("superseded_by")
        except ValueError:
            by = None
        if by and node_id in rows and rows[node_id]["status"] == "superseded":
            superseders[node_id].add(by)

    restore, keep, unjudged = [], [], []
    reasons = Counter()
    for node_id, row in rows.items():
        if row["status"] != "superseded":
            continue
        if since and (row["metadata"].get("superseded_at") or "") < since:
            reasons["out of range (--since)"] += 1
            continue
        candidates = superseders.get(node_id, set())
        if not candidates:
            unjudged.append(node_id)
            reasons["no superseded_by recorded"] += 1
            continue
        if any(str(c).startswith("manual") for c in candidates):
            keep.append((node_id, "manual"))
            reasons["kept: manual"] += 1
            continue
        known = [c for c in candidates if c in rows]
        if not known:
            unjudged.append(node_id)
            reasons["superseder no longer exists"] += 1
            continue
        old = dict(row, status="active")  # judge as the active row it was
        verdict = None
        for by in known:
            new = rows[by]
            if node_id in cited_supersession_targets(new["content"]):
                verdict = "explicit citation"
                break
            similarity = _cosine(embeddings.get(by), embeddings.get(node_id))
            if may_supersede(new, old, similarity):
                verdict = "policy"
                break
        if verdict:
            keep.append((node_id, verdict))
            reasons[f"kept: {verdict}"] += 1
        else:
            restore.append(node_id)
            reasons[f"restore: {row['event_type'] or 'untyped'}"] += 1
    return {"restore": restore, "keep": keep, "unjudged": unjudged, "reasons": reasons, "rows": rows}


def apply(conn: sqlite3.Connection, node_ids: list, rows: dict) -> int:
    now = datetime.now(timezone.utc).isoformat()
    restored = 0
    for node_id in node_ids:
        meta = dict(rows[node_id]["metadata"])
        previous = meta.pop("superseded_by", None)
        meta.pop("superseded", None)
        meta.pop("superseded_at", None)
        conn.execute(
            "UPDATE memories SET status = 'active', valid_until = NULL, metadata = ? WHERE node_id = ?",
            (json.dumps(meta), node_id),
        )
        conn.execute(
            "DELETE FROM edges WHERE edge_type = 'supersedes' AND target_id = ?", (node_id,)
        )
        conn.execute(
            "INSERT INTO forgetting_log (node_id, content_preview, event_type, reason, deleted_at, metadata) "
            "VALUES (?, ?, ?, 'supersession_reverted', ?, ?)",
            (node_id, (rows[node_id]["content"] or "")[:200], rows[node_id]["event_type"] or "",
             now, json.dumps({"was_superseded_by": previous})),
        )
        restored += 1
    conn.commit()
    return restored


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=None, help="store to repair (default: $CAIRN_HOME/cairn.db)")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument("--since", default="", metavar="YYYY-MM-DD",
                        help="only review rows superseded on or after this date")
    parser.add_argument("--show", type=int, default=0, help="print the first N rows that would be restored")
    args = parser.parse_args()

    db = args.db or _default_db()
    if not db.exists():
        print(f"no store at {db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(str(db), timeout=30)
    try:
        result = plan(conn, since=args.since)
        print(f"store: {db}")
        for reason, count in sorted(result["reasons"].items()):
            print(f"  {count:5d}  {reason}")
        print(f"restore {len(result['restore'])} | keep superseded {len(result['keep'])} "
              f"| left alone {len(result['unjudged'])}")
        for node_id in result["restore"][: args.show]:
            row = result["rows"][node_id]
            print(f"  + {node_id} [{row['project'] or '-'}/{row['event_type'] or '-'}] "
                  f"{' '.join((row['content'] or '').split())[:110]}")
        if not args.apply:
            print("dry run — pass --apply to restore")
            return 0
        print(f"restored {apply(conn, result['restore'], result['rows'])} memories")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
