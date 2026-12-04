"""Whether surfaced memory gets used.

``query_log`` records, per session, which memories the hooks and packets
rendered. The session's Claude Code transcript shows what the agent did next.
A shown memory counts as used when the agent cites or fetches its id (the
rendered 12-character prefix), or edits a file the memory's
``metadata.paths`` names. Sessions without a transcript on this machine are
counted but not scored.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _path_named(path: str, mem_paths: Iterable[str]) -> bool:
    p = path.strip("/")
    for m in mem_paths:
        m = (m or "").strip("/").lstrip("./")
        if m and (p == m or p.endswith("/" + m)):
            return True
    return False


def _transcript_signals(path: Path) -> tuple:
    """(text the agent wrote or sent to tools, files it edited)."""
    texts: List[str] = []
    edited: List[str] = []
    try:
        with open(path, errors="replace") as f:
            for line in f:
                if '"assistant"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "assistant":
                    continue
                for c in (entry.get("message") or {}).get("content") or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "text":
                        texts.append(str(c.get("text") or ""))
                    elif c.get("type") == "tool_use":
                        inp = c.get("input") or {}
                        texts.append(json.dumps(inp))
                        if c.get("name") in _EDIT_TOOLS and isinstance(inp, dict) and inp.get("file_path"):
                            edited.append(str(inp["file_path"]))
    except OSError:
        pass
    return "\n".join(texts), edited


def _find_transcript(root: Path, session_id: str) -> Optional[Path]:
    hits = list(root.glob(f"*/{session_id}.jsonl"))
    return hits[0] if hits else None


def measure(conn, *, transcripts_root: Path, days: int = 30, max_sessions: int = 300) -> Dict[str, Any]:
    since = time.time() - days * 86400
    rows = conn.execute(
        """SELECT session_id, surfaced_ids FROM query_log
           WHERE ts >= ? AND session_id IS NOT NULL AND session_id != ''
             AND surfaced_ids IS NOT NULL AND surfaced_ids != '[]'
           ORDER BY ts DESC""",
        (since,),
    ).fetchall()
    by_session: Dict[str, Set[str]] = {}
    for session_id, ids_json in rows:
        try:
            ids = json.loads(ids_json) or []
        except ValueError:
            continue
        if session_id not in by_session and len(by_session) >= max_sessions:
            continue
        by_session.setdefault(session_id, set()).update(str(i) for i in ids if i)

    surfaced = used = with_transcript = 0
    used_ids: List[str] = []
    root = Path(transcripts_root)
    for session_id, ids in by_session.items():
        path = _find_transcript(root, session_id) if root.is_dir() else None
        if path is None:
            continue
        with_transcript += 1
        text, edited = _transcript_signals(path)
        for mem_id in ids:
            surfaced += 1
            hit = mem_id[:12] in text
            if not hit and edited:
                row = conn.execute("SELECT metadata FROM memories WHERE node_id = ?", (mem_id,)).fetchone()
                try:
                    paths = (json.loads(row[0]) or {}).get("paths") or [] if row and row[0] else []
                except ValueError:
                    paths = []
                hit = any(_path_named(e, paths) for e in edited)
            if hit:
                used += 1
                used_ids.append(mem_id)
    return {"days": days, "sessions": len(by_session), "sessions_with_transcript": with_transcript,
            "surfaced": surfaced, "used": used, "used_ids": used_ids,
            "rate": (used / surfaced) if surfaced else None}
