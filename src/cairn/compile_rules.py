"""``cairn compile``: a project's durable memories as an always-loaded file.

An agent rarely asks the store for anything, and pushed memory has to match
the moment. What reliably reaches every session is a small file the repo's
CLAUDE.md imports. This module picks a project's best durable memories
(preferences, constraints, gotchas, lessons, decisions), renders them as one
line each, and writes ``.claude/cairn-rules.md`` plus a managed import in
CLAUDE.md. Regenerating changes a file in the repo, so the user reviews the
change as a diff.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from cairn.cleanup import archive_reason
from cairn.memory_format import summary_of

RULES_FILE = ".claude/cairn-rules.md"
IMPORT_BEGIN = "<!-- Cairn:RULES:BEGIN — managed by cairn compile -->"
IMPORT_END = "<!-- Cairn:RULES:END -->"
_IMPORT_BLOCK_RE = re.compile(r"<!-- Cairn:RULES:BEGIN.*?<!-- Cairn:RULES:END -->", re.S)

# Section, and weight: a stated rule outranks a lesson, a lesson a decision.
_TYPES = {
    "user_preference": ("Rules", 3.0),
    "constraint": ("Rules", 3.0),
    "error_pattern": ("Gotchas", 2.5),
    "lesson_learned": ("Gotchas", 2.0),
    "decision": ("Decisions", 1.5),
}
_SECTIONS = ("Rules", "Gotchas", "Decisions")

# A record of what happened rather than a rule ("PR #417 shipped", "merged").
_NARRATIVE_RE = re.compile(
    r"\b(shipped|merged|landed|completed?|deploy(?:ed)?|repaired|fixed|implemented|handoff|"
    r"investigation|sweep|draft, branch|branch [\w/-]+[ ,)]|PR #?\d+|commits? [0-9a-f]{7}|"
    r"monitoring session|session \d{4}-\d\d-\d\d|\bdone\b|stage \d|my mistake|"
    r"I (?:ran|added|assumed|flagged|had)\b)",
    re.I)
# What someone said, verbatim: it belongs in the store, not in a repo file
# that others read.
_QUOTED_SPEECH_RE = re.compile(r"\b(user'?s words|said|told me|called out)\b\s*[:\"“]", re.I)
# Words that state a rule.
_RULE_RE = re.compile(r"\b(never|always|must|don't|do not|should(?:n't)?|avoid|prefer|instead of)\b", re.I)
# Stated by the user or a standing constraint: kept even when phrased as an event.
_RULE_TYPES = frozenset({"user_preference", "constraint"})
_HALF_LIFE_DAYS = 180.0


def _score(event_type: str, summary: str, access: int, feedback: float, priority: int,
           created_at: str, now: datetime) -> float:
    weight = _TYPES[event_type][1]
    s = weight * (1.0 + 0.5 * math.log1p(max(access, 0))) * (1.0 + max(min(feedback, 1.0), -0.9))
    s *= 1.0 + 0.15 * (int(priority or 3) - 3)
    if _RULE_RE.search(summary):
        s *= 1.5
    try:
        age = (now - datetime.fromisoformat(created_at)).days
        s *= 0.5 ** (max(age, 0) / _HALF_LIFE_DAYS)
    except (TypeError, ValueError):
        pass
    return s


def select_rules(db, project: str, *, max_chars: int = 6000,
                 exclude: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The project's best durable memories, best first, within *max_chars*
    of rendered lines. *exclude* holds ids or id prefixes to leave out."""
    excluded = [e for e in exclude if e]
    now = datetime.now(timezone.utc)
    rows = db._conn.execute(
        f"""SELECT node_id, content, metadata, COALESCE(event_type, ''), created_at,
                   COALESCE(access_count, 0), COALESCE(priority, 3)
            FROM memories
            WHERE (status IS NULL OR status = 'active') AND project = ?
              AND event_type IN ({",".join("?" * len(_TYPES))})""",
        (project, *_TYPES),
    ).fetchall()
    scored = []
    for node_id, content, meta_json, event_type, created_at, access, priority in rows:
        if any(node_id.startswith(e) for e in excluded):
            continue
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except ValueError:
            meta = {}
        if meta.get("superseded") or meta.get("flagged_for_review"):
            continue
        if archive_reason(content or "", event_type, meta):
            continue
        summary = summary_of(content or "", meta)
        if not summary or _QUOTED_SPEECH_RE.search(summary):
            continue
        # A record of what was done is not a rule, even when it mentions one.
        if event_type not in _RULE_TYPES and _NARRATIVE_RE.search(summary):
            continue
        feedback = float(meta.get("feedback_score") or 0.0)
        scored.append((_score(event_type, summary, int(access), feedback, int(priority),
                              str(created_at or ""), now),
                       {"id": node_id, "type": event_type, "summary": summary,
                        "created": str(created_at or "")[:10]}))
    scored.sort(key=lambda t: -t[0])
    out, used = [], 0
    for _, item in scored:
        line = _line(item)
        if used + len(line) + 1 > max_chars:
            continue
        out.append(item)
        used += len(line) + 1
    return out


def _line(item: Dict[str, Any]) -> str:
    return f"- {item['summary']} (`{item['id'][:12]}`, {item['created']})"


def render(project: str, items: List[Dict[str, Any]]) -> str:
    """The rules file: a header, then one line per memory under its section."""
    lines = [
        f"# Cairn rules for {project}",
        "",
        "Generated by `cairn compile` from the Cairn memory store; regenerated, so edit the",
        "memory, not this file. To drop a line, add its id to `compile.exclude` in",
        "`~/.cairn/config.json`. Check a rule against the code before relying on it.",
    ]
    for section in _SECTIONS:
        chosen = [i for i in items if _TYPES[i["type"]][0] == section]
        if chosen:
            lines += ["", f"## {section}", ""] + [_line(i) for i in chosen]
    return "\n".join(lines) + "\n"


def write_rules(repo: str, text: str) -> str:
    """Write the rules file and make sure CLAUDE.md imports it once.
    Returns created, updated or unchanged."""
    root = Path(repo)
    target = root / RULES_FILE
    old = target.read_text() if target.exists() else None
    md = root / "CLAUDE.md"
    md_text = md.read_text() if md.exists() else ""
    block = f"{IMPORT_BEGIN}\n@{RULES_FILE}\n{IMPORT_END}"
    if _IMPORT_BLOCK_RE.search(md_text):
        new_md = _IMPORT_BLOCK_RE.sub(lambda _m: block, md_text)
    else:
        sep = "" if not md_text or md_text.endswith("\n\n") else ("\n" if md_text.endswith("\n") else "\n\n")
        new_md = md_text + sep + block + "\n"
    if old == text and new_md == md_text:
        return "unchanged"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    if new_md != md_text:
        md.write_text(new_md)
    return "created" if old is None else "updated"


def compile_config() -> Dict[str, Any]:
    """The ``compile`` section of config.json: ``repos`` maps a checkout to
    its project slug for the nightly job; ``exclude`` lists ids to leave out;
    ``max_chars`` caps the file."""
    from cairn.paths import cairn_home
    try:
        data = json.loads((cairn_home() / "config.json").read_text())
        return dict((data or {}).get("compile") or {})
    except Exception:
        return {}


def compile_repo(db, repo: str, project: str, *, write: bool,
                 max_chars: Optional[int] = None) -> Dict[str, Any]:
    cfg = compile_config()
    items = select_rules(db, project, max_chars=int(max_chars or cfg.get("max_chars", 6000)),
                         exclude=cfg.get("exclude") or [])
    text = render(project, items)
    action = write_rules(repo, text) if write else "dry-run"
    return {"text": text, "count": len(items), "action": action,
            "path": str(Path(repo) / RULES_FILE)}
