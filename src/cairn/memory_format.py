"""Memory format: one-line summaries and file paths.

Every memory carries ``metadata["summary"]``: the line an agent sees in
surfaced blocks and query results. The full content is fetched by id
(``cairn_query(ids=[...])``) only when the summary is not enough. A caller can
write the summary; otherwise it is derived from the content here.

``metadata["paths"]`` lists the repo-relative files a memory is about, so a
memory can be found from the file being edited without a semantic guess.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, Optional

MAX_SUMMARY_CHARS = 280

_WS_RE = re.compile(r"\s+")
# A sentence ends at . ! or ? followed by whitespace (not "v1.5" or "e.g.x").
_SENTENCE_END_RE = re.compile(r"[.!?](?=\s)")
# Periods that end an abbreviation or a list number, not a sentence.
_FALSE_END_RE = re.compile(r"(?:\b(?:e\.g|i\.e|etc|vs|approx|cf|incl|no)\.|(?:^|\s)\d{1,2}\.)$", re.IGNORECASE)


def _one_line(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def cap_summary(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    """Collapse whitespace and fit *text* within *limit* characters, cutting
    at the last sentence end, else the last word boundary (marked with …)."""
    line = _one_line(text)
    if len(line) <= limit:
        return line
    window = line[: limit + 1]
    ends = [m.end() for m in _SENTENCE_END_RE.finditer(window)
            if m.end() <= limit and not _FALSE_END_RE.search(window[: m.end()])]
    # Prefer a whole sentence when it keeps at least a third of the budget.
    if ends and ends[-1] >= limit // 3:
        return window[: ends[-1]].strip()
    # One character is reserved for the ellipsis.
    cut = window[:limit - 1].rstrip()
    space = cut.rfind(" ")
    if space >= limit // 3:
        cut = cut[:space]
    return cut.rstrip(" ,;:-(") + "…"


def derive_summary(content: str) -> str:
    """The summary for content stored without one."""
    return cap_summary(content)


def summary_of(content: str, metadata: Optional[dict]) -> str:
    """The summary to render for a memory: the stored one, else derived."""
    stored = (metadata or {}).get("summary") if isinstance(metadata, dict) else None
    if isinstance(stored, str) and stored.strip():
        return cap_summary(stored)
    return derive_summary(content)


def normalize_paths(paths: Any) -> List[str]:
    """A de-duplicated list of non-empty path strings."""
    if paths is None:
        return []
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, Iterable):
        return []
    out: List[str] = []
    for p in paths:
        if not isinstance(p, str):
            continue
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out


# Event types whose paths are worth reading off the text: knowledge about a
# file. A record of what was done names files too, but nobody needs it
# surfaced when they open them.
PATH_TYPES = frozenset({"decision", "lesson_learned", "error_pattern", "constraint"})

_PATH_EXTS = ("kt|kts|swift|ts|tsx|js|jsx|mjs|cjs|ex|exs|py|java|go|rs|rb|md|json|yaml|yml|toml|"
              "sql|gradle|sh|css|scss|html|xml|plist|proto|c|h|cc|cpp|m|mm")
# Repo-relative: at least one directory, a known extension, and not part of a
# URL, an absolute path or a home path (those are not in any repo).
_PATH_RE = re.compile(
    rf"(?<![\w/.~:@-])((?:[\w.@-]+/)+[\w.@-]+\.(?:{_PATH_EXTS}))(?![\w/])")


def extract_paths(content: str, limit: int = 8) -> List[str]:
    """Repo-relative file paths named in *content*, in order, de-duplicated."""
    out: List[str] = []
    for m in _PATH_RE.finditer(content or ""):
        p = m.group(1).lstrip("./")
        if p.startswith("..") or "//" in p or p in out:
            continue
        out.append(p)
        if len(out) >= limit:
            break
    return out
