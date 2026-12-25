"""Lean Cairn hook server — fast in-daemon memory surfacing over a Unix socket.

This is a clean-room reimplementation of the daemon-side hook path (the previous
implementation was closed "Pro" code and is absent from the open-core
distribution).  It is deliberately scoped to a single job: answer
``surface_memories`` requests in milliseconds using the already-warm store and
the already-loaded ONNX model, and return a token-budgeted ``[MEMORY]`` block
for the client (``cairn/hooks/fast_hook.py``) to print into the model's context.

Design goals (driven by the historical failure mode — see ~/.cairn/LESSONS.md):

* **Never block the session.**  ``surface_memories`` is informational; on *any*
  error we return an empty output and exit code 0.  If this socket is down the
  client skips the hook entirely (no slow Python/ONNX fallback stampede).
* **Never block the event loop.**  The DB/embedding query is CPU-bound and is
  submitted to the daemon's shared ``_SQLITE_EXECUTOR`` — the same serialization
  the MCP handlers use — which also avoids the macOS sqlite-vec SIGSEGV race.
* **Token-lean by construction.**  Budgets (result count, relevance floor,
  preview length, total block size, per-file debounce) are config-driven with
  conservative defaults and read from ``~/.cairn/config.json`` under ``surface``.
* **Quiet.**  Empty/watchdog probe connections are handled without log noise
  (the old server logged every 15s watchdog ping as ``unknown``, growing
  hooks.log unbounded).

Five hooks are handled: ``surface_memories`` (file edits), ``surface_prompt``
(the user's prompt) and ``surface_error`` (a failed Bash command) render a
block synchronously; ``pre_compact_capture`` and ``session_end`` are
fire-and-forget background capture.  Every other hook name returns an empty no-op response so wiring an
unexpected hook can never do harm.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger("cairn.hook_server")


def _cairn_home() -> Path:
    return Path(os.environ.get("CAIRN_HOME", os.path.expanduser("~/.cairn")))


# Must resolve to the same path the client uses (fast_hook.py: ~/.cairn/hook.sock).
SOCK_PATH: Path = _cairn_home() / "hook.sock"

# Conservative defaults; override any subset via ~/.cairn/config.json:
#   {"surface": {"limit": 3, "relevance_floor": 0.30, ...}}
_DEFAULTS: Dict[str, Any] = {
    "limit": 3,              # max memories surfaced per edit
    "relevance_floor": 0.30,  # drop anything below this score
    # Prompt and failed-command surfacing: minimum absolute match (raw cosine
    # + 0.01 x cross-encoder logit). Below it the hook stays silent.
    "match_floor": 0.57,
    "preview_chars": 100,    # per-memory preview truncation
    "debounce_s": 20.0,      # same file surfaced at most once per window
    "max_block_chars": 600,  # hard cap on the whole injected block
    # Prompt and failed-command surfacing: the best match's full text is added
    # (once per session) when its match reaches this; summaries rarely carry
    # the endpoint, field or command the agent needs. Top hits at >= 0.70 were
    # relevant 96% of the time on the judged probe sets.
    "full_text_match": 0.75,
    "full_text_chars": 2500,  # cap on that full text
    "project_debounce_s": 600.0,  # project-knowledge briefing at most every 10 min
    "budget_ms": 800,        # max time an edit waits for surfacing (0 = no limit)
}

# Surfacing that outlived its budget, keyed by session: the block is handed to
# that session's next surfacing call instead of being thrown away.
_late_surfacing: Dict[str, "asyncio.Future"] = {}
_MAX_LATE_SURFACING = 64

# transcript_path -> (size_bytes, monotonic_time) of the last stored digest.
# A host that ends and restarts its client process constantly fires
# SessionEnd on every cycle; without this each one costs an LLM call and
# stores a near-duplicate summary of the same conversation.
_digested_transcripts: Dict[str, "tuple[int, float]"] = {}
_MAX_DIGESTED_TRANSCRIPTS = 512
_DIGEST_MIN_NEW_BYTES = 4000

# Per-project debounce for the knowledge-briefing pass (pass 2).
_last_project_surfaced: Dict[str, float] = {}

# Event types worth surfacing in the project-knowledge briefing — durable
# knowledge only, never episodic exhaust.
_KNOWLEDGE_SURFACE_TYPES = frozenset({
    "decision", "lesson_learned", "constraint", "advisor_insight", "user_preference",
})

# What a prompt can recall: durable knowledge plus known error fixes.
_PROMPT_SURFACE_TYPES = _KNOWLEDGE_SURFACE_TYPES | frozenset({"error_pattern"})

# What a failed command can recall: known failures and their fixes only.
_ERROR_SURFACE_TYPES = frozenset({"error_pattern", "lesson_learned"})

# A prompt shorter than this ("go ahead", "yes") describes no information need.
_MIN_PROMPT_WORDS = 3
_MAX_QUERY_CHARS = 1000

# Blocks computed on an event where the client cannot inject context
# (Antigravity's PostToolUse), delivered with that session's next
# surface_prompt call.
_pending_context: Dict[str, str] = {}
# session -> last prompt surfaced. Antigravity's PreInvocation can fire before
# every model call of a turn with the same prompt.
_last_prompt: Dict[str, str] = {}
# session_id -> memory ids whose full text the session has already been given.
_full_text_given: Dict[str, set] = {}
# Sessions already asked for lessons (Stop hook): once per session.
_lessons_prompted: set = set()
_LESSONS_MIN_EDITS = 5
_EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"})
_LESSONS_REASON = (
    "Before you finish: did this session establish something a later session in this repo "
    "will need and cannot get from the code, `git log` or the PRs? That means a gotcha "
    "(symptom, cause, fix), a contract with another repo or service, a decision and the "
    "alternative it rejected, an environment fact, or a rule the user stated. If so, use the "
    "cairn-lessons skill: propose at most three short edits to the repo's CLAUDE.md, docs/ or "
    "LESSONS.md, shown as a diff, and apply only what the user approves. If not, finish "
    "without mentioning this."
)
# (session, file) pairs already given that file's path-keyed memories.
_path_surfaced: set = set()
_MAX_PATH_SURFACED = 4096
_PATH_SURFACE_LIMIT = 3
_MAX_SESSION_ENTRIES = 256

# (session, error signature) -> monotonic time last surfaced. A retry loop on
# the same failure must not re-inject the same fix every attempt.
_last_error_surfaced: Dict[str, float] = {}
_ERROR_DEBOUNCE_S = 600.0

_ERROR_LINE_RE = re.compile(
    r"error|exception|fail|fatal|denied|not found|cannot|can't|unable|refused|traceback",
    re.IGNORECASE,
)
_EXIT_CODE_LINE_RE = re.compile(r"^\s*exit code \d+\s*$", re.IGNORECASE)

_TOKEN_SPLIT_RE = re.compile(r"[_\-.\s]+")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _natural_tokens(name: str) -> str:
    """Turn an identifier ("VehicleSpecService.kt", "sync_cursor_race") into
    natural lowercase words ("vehicle spec service", "sync cursor race").

    Matters because the query pipeline classifies CamelCase/snake_case/paths
    as keyword-sufficient and SKIPS the vector channel — which is exactly the
    old failure mode: a filename-lexical query structurally blind to plans,
    decisions, and lessons that lack file locality.
    """
    stem = name.rsplit(".", 1)[0] if "." in name else name
    words = []
    for part in _TOKEN_SPLIT_RE.split(stem):
        words.extend(_CAMEL_SPLIT_RE.sub(" ", part).split())
    return " ".join(w.lower() for w in words if w)

# Per-file debounce state (process-local; fine for a single long-lived daemon).
# Bounded: pruned opportunistically on insert so a long-lived daemon that has
# touched tens of thousands of distinct files doesn't grow this forever.
_last_surfaced: Dict[str, float] = {}
_MAX_DEBOUNCE_ENTRIES = 512

# The asyncio server handle (set by start_hook_server, cleared by stop).
_server: "asyncio.AbstractServer | None" = None

# (st_dev, st_ino) of the socket file THIS process bound. stop_hook_server
# only unlinks the path when it still points at our inode — a successor
# daemon that re-bound the same path owns a different inode and must not
# have its socket deleted by a stale process's shutdown.
_bound_inode: "tuple[int, int] | None" = None

# _cfg cache: (config_path, mtime, resolved_dict). The surface hook fires on
# every edit; re-reading + re-parsing config.json each time is wasted I/O.
_cfg_cache: "tuple[Path, float, Dict[str, Any]] | None" = None


def _cfg() -> Dict[str, Any]:
    """Read the ``surface`` config block, falling back to defaults per-key.

    Cached on (path, mtime); the file is only re-read when it changes.
    """
    global _cfg_cache
    path = _cairn_home() / "config.json"
    try:
        mtime = path.stat().st_mtime
        if _cfg_cache is not None and _cfg_cache[0] == path and _cfg_cache[1] == mtime:
            return dict(_cfg_cache[2])
        data = json.loads(path.read_text())
        s = data.get("surface", {}) or {}
        resolved = {k: s.get(k, v) for k, v in _DEFAULTS.items()}
        _cfg_cache = (path, mtime, resolved)
        return dict(resolved)
    except Exception:
        return dict(_DEFAULTS)


def _session_digests_enabled() -> bool:
    """LLM digests of whole sessions are opt-in::

        {"capture": {"session_digests": true}}

    They record what a session did, which git and the PRs already hold, and
    most were never retrieved."""
    try:
        data = json.loads((_cairn_home() / "config.json").read_text())
        return bool(((data or {}).get("capture") or {}).get("session_digests", False))
    except Exception:
        return False


def _prune_debounce(now: float, debounce_s: float) -> None:
    """Keep the debounce dict bounded: drop expired entries; if still over the
    cap (many files inside one window), drop the oldest."""
    if len(_last_surfaced) < _MAX_DEBOUNCE_ENTRIES:
        return
    expired = [k for k, t in _last_surfaced.items() if now - t >= debounce_s]
    for k in expired:
        del _last_surfaced[k]
    while len(_last_surfaced) >= _MAX_DEBOUNCE_ENTRIES:
        oldest = min(_last_surfaced, key=_last_surfaced.get)
        del _last_surfaced[oldest]


_PATCH_FILE_RE = re.compile(r"\*\*\* (?:Update|Add) File: ([^\n\"\\]+)")


def _file_path_from_payload(payload: Dict[str, Any]) -> str:
    """Extract the edited file path from a tool payload: Claude Code's
    file_path, or the first file in a Codex apply_patch."""
    ti = payload.get("tool_input")
    raw = ti if isinstance(ti, str) else ""
    if isinstance(ti, str):
        try:
            ti = json.loads(ti)
        except Exception:
            ti = None
    if isinstance(ti, dict) and (ti.get("file_path") or ti.get("path")):
        return ti.get("file_path") or ti.get("path")
    if payload.get("tool_name") == "apply_patch":
        m = _PATCH_FILE_RE.search(raw or json.dumps(ti))
        if m:
            return m.group(1).strip()
    return ""


_SKIP_DIRS = ("node_modules/", "/deps/", "/_build/", "/.git/", "/build/", "/dist/")
_MAX_BASH_FILES = 3


def _files_from_bash(command: str, cwd: str) -> list:
    """Existing files a shell command reads or edits (``sed -n '1,40p' f``,
    ``grep x f``, ``sed -i ... f``, ``cd d && cat f``), resolved against the
    working directory and any ``cd`` before them. Agents read and edit
    through Bash as often as through Read/Edit."""
    import shlex
    try:
        tokens = shlex.split(command.replace("&&", " && ").replace(";", " ; ").replace("|", " | "))
    except ValueError:
        tokens = command.split()
    base, out, after_cd = cwd or os.getcwd(), [], False
    for tok in tokens:
        if after_cd:
            after_cd = False
            cand = tok if os.path.isabs(tok) else os.path.join(base, tok)
            if os.path.isdir(cand):
                base = os.path.normpath(cand)
            continue
        if tok == "cd":
            after_cd = True
            continue
        if tok.startswith("-") or ("/" not in tok and "." not in tok):
            continue
        cand = os.path.normpath(tok if os.path.isabs(tok) else os.path.join(base, tok))
        if not os.path.isfile(cand) or any(d in cand for d in _SKIP_DIRS) or cand in out:
            continue
        out.append(cand)
        if len(out) >= _MAX_BASH_FILES:
            break
    return out


def _do_surface(payload: Dict[str, Any]) -> str:
    """Synchronous surfacing. Runs in the DB executor. Returns a
    ``[MEMORY_CONTEXT]`` packet block (rendered by
    context_handlers.build_context_packet — one rendering path shared with
    the MCP ``context_packet`` tool), or ``""`` when there is nothing worth
    injecting.

    Two passes, both semantic (vector channel ON — see _natural_tokens):

    1. File context — what do we know that's relevant to this file?
       (FILE_EDIT profile, per-file debounce)
    2. Project knowledge briefing — active decisions/lessons/constraints for
       this project, regardless of file locality. This is what makes business
       and technical *plans* reachable from a coding session.
       (PLANNING profile, knowledge types only, long per-project debounce)
    """
    cfg = _cfg()
    file_path = _file_path_from_payload(payload)
    bash_files: list = []
    if not file_path and payload.get("tool_name") == "Bash":
        raw = payload.get("tool_input")
        try:
            ti = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except ValueError:
            ti = {}
        bash_files = _files_from_bash(str((ti or {}).get("command") or ""),
                                      payload.get("cwd") or payload.get("project") or "")
        file_path = bash_files[0] if bash_files else ""
    if not file_path:
        return ""

    now = time.monotonic()
    floor = float(cfg["relevance_floor"])
    budget = int(cfg["max_block_chars"])
    # ~4 chars/token: the packet's own token budget is the primary bound,
    # the char budget below is the backstop.
    packet_budget = max(120, budget // 4)
    session_id = payload.get("session_id") or None

    import cairn.bridge as _bridge
    from cairn.project_scope import find_repo_root, is_within, resolve_project
    from cairn.server import context_handlers as _ctx

    # The client only knows a directory. Memories are scoped by project slug,
    # and a worktree directory ("feature-x") names nothing — resolve both the
    # session and the edited file to the repository they belong to.
    session_dir = payload.get("project") or payload.get("cwd") or ""
    project = resolve_project(session_dir)
    file_root = find_repo_root(file_path)
    if file_root:
        file_project = resolve_project(file_root)
    elif is_within(file_path, session_dir):
        file_project = project
    else:
        # A plan file, a scratchpad, a file under $HOME: its name says nothing
        # about any project ("quiet harbor plans"), so there is no file
        # context to recall.
        file_project = ""

    lines: list = []
    pass1_used: set = set()

    # --- Pass 0: memories that name this file (exact path, once per session) ---
    if file_project:
        for path in (bash_files or [file_path]):
            try:
                path_lines, path_ids = _path_memories(path, file_project, session_id)
                lines.extend(path_lines)
                pass1_used |= path_ids
            except Exception as e:
                logger.debug("surface path pass failed: %s", e)

    def _emit(pkt) -> None:
        if pkt.get("memories_used"):
            lines.extend(pkt["packet_markdown"].splitlines())
        try:
            from cairn.telemetry import track_context_packet
            track_context_packet(pkt.get("metrics"), surface="hook")
        except Exception:
            pass

    # --- Pass 1: file-context recall (per-file debounce) ---
    _prev = _last_surfaced.get(file_path)
    # None = never surfaced: always eligible. (A 0.0 default broke on freshly
    # booted CI runners — time.monotonic() is boot-relative, so uptime <
    # debounce_s made the FIRST surface of every file look debounced.)
    if file_project and (_prev is None or now - _prev >= float(cfg["debounce_s"])):
        # Record the attempt even when empty so we don't re-query the same
        # file for every keystroke-triggered edit within the window.
        _prune_debounce(now, float(cfg["debounce_s"]))
        _last_surfaced[file_path] = now

        filename = os.path.basename(file_path)
        dirname = os.path.basename(os.path.dirname(file_path))
        try:
            pkt = _ctx.build_context_packet(
                _bridge._get_store(),
                task=f"{_natural_tokens(filename)} {_natural_tokens(dirname)}".strip(),
                files=[file_path],
                scope={"project": file_project, "session_id": session_id},
                mode="before_edit",
                budget_tokens=packet_budget,
                include_receipt=False,
                min_seed_relevance=floor,
                exclude_ids=pass1_used,
            )
            pass1_used |= set(pkt.get("memories_used") or [])
            _emit(pkt)
        except Exception as e:
            logger.debug("surface pass 1 failed: %s", e)

    # --- Pass 2: project knowledge briefing (long per-project debounce) ---
    _pprev = _last_project_surfaced.get(project) if project else None
    if project and (_pprev is None or now - _pprev >= float(cfg["project_debounce_s"])):
        _last_project_surfaced[project] = now
        try:
            pkt = _ctx.build_context_packet(
                _bridge._get_store(),
                task=f"{_natural_tokens(project)} architecture decisions constraints lessons plans",
                scope={"project": project, "session_id": session_id},
                mode="planning",
                budget_tokens=packet_budget,
                include_receipt=False,
                min_seed_relevance=floor,
                event_types=_KNOWLEDGE_SURFACE_TYPES,
                exclude_ids=pass1_used,
            )
            _emit(pkt)
        except Exception as e:
            logger.debug("surface pass 2 failed: %s", e)

    return _fit_block(lines, budget)


def _checkout_root(path: str) -> str:
    """The checkout (main or linked worktree) containing *path*, or ""."""
    d = os.path.dirname(os.path.realpath(path))
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return ""
        d = parent


def _path_matches(rel: str, mem_path: str) -> bool:
    """A memory's path names *rel* when either ends with the other on a path
    boundary: memories are written relative to whichever directory the agent
    was in ("lib/crew/watch.ex" for "apps/crew_core/lib/crew/watch.ex")."""
    a, b = rel.strip("/"), mem_path.strip("/").lstrip("./")
    if not a or not b:
        return False
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _file_changed_at(root: str, rel: str) -> str:
    """ISO time of the file's last commit, or "" (not tracked, no git)."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", root, "log", "-1", "--format=%cI", "--", rel],
                             capture_output=True, text=True, timeout=2)
        return out.stdout.strip()
    except Exception:
        return ""


def _path_memories(file_path: str, project: str, session_id) -> tuple:
    """Lines and ids for the memories whose ``metadata.paths`` name this file.
    Exact, not semantic: what the store says about this file, once per
    session, marked when the file has changed since the memory was written."""
    from datetime import datetime

    key = (str(session_id or ""), file_path)
    if key in _path_surfaced:
        return [], set()
    if len(_path_surfaced) >= _MAX_PATH_SURFACED:
        _path_surfaced.clear()
    _path_surfaced.add(key)

    root = _checkout_root(file_path)
    rel = os.path.relpath(os.path.realpath(file_path), root) if root else os.path.basename(file_path)
    import cairn.bridge as _bridge
    from cairn.memory_format import summary_of
    db = _bridge._get_store()
    rows = db._conn.execute(
        """SELECT node_id, content, metadata, created_at, COALESCE(project, '') FROM memories
           WHERE (status IS NULL OR status = 'active') AND metadata LIKE ?""",
        (f'%"paths"%{os.path.basename(rel)}%',),
    ).fetchall()
    hits = []
    for node_id, content, meta_json, created_at, mem_project in rows:
        if mem_project and mem_project != project:
            continue
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except ValueError:
            continue
        if meta.get("superseded") or not any(_path_matches(rel, p) for p in meta.get("paths") or []):
            continue
        hits.append((str(created_at or ""), node_id, content or "", meta))
    if not hits:
        return [], set()
    hits.sort(reverse=True)
    hits = hits[:_PATH_SURFACE_LIMIT]

    changed = _file_changed_at(root, rel) if root else ""
    lines = [f"[MEMORY_CONTEXT] About {rel}:"]
    for created_at, node_id, content, meta in hits:
        line = f"- `{node_id[:12]}`: {summary_of(content, meta)}"
        try:
            if changed and datetime.fromisoformat(changed) > datetime.fromisoformat(created_at):
                line += f" (written {created_at[:10]}; the file has changed since)"
        except ValueError:
            pass
        lines.append(line)
    ids = {h[1] for h in hits}
    try:
        db.record_surfacing(query_text=f"path:{rel}", session_id=session_id or None,
                            project=project, surfaced_ids=sorted(ids),
                            result_count=len(ids), top_score=1.0)
    except Exception as e:
        logger.debug("path surfacing accounting failed: %s", e)
    return lines, ids


def _fit_block(lines: list, budget: int) -> str:
    """Join packet lines under the character budget, never ending on a
    dangling header/section line with no entries under it."""
    if not lines:
        return ""

    def _is_header(ln: str) -> bool:
        return ln.rstrip().endswith(":") and not ln.lstrip().startswith("- ")

    def _next_content(i: int) -> str:
        return next((ln for ln in lines[i + 1:] if ln.strip()), "")

    # A section header whose next non-blank line is another header (or
    # nothing) has no entries under it.
    lines = [ln for i, ln in enumerate(lines)
             if not (_is_header(ln) and (not _next_content(i) or _is_header(_next_content(i))))]
    out: list = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        out.append(line)
        used += len(line) + 1
    while out and (out[-1].startswith("[MEMORY") or out[-1].rstrip().endswith(":")
                   or not out[-1].strip()):
        out.pop()
    return "\n".join(out) if out else ""


def _surface_query(payload: Dict[str, Any], *, task: str, mode: str,
                   event_types: frozenset) -> str:
    """One store-wide packet query that prefers the session's project,
    rendered under the hook budget. Fail-open: any error is an empty block.

    Store-wide because a cross-repo contract or infra fact stored from another
    repo is the knowledge this repo can't supply, and project-first scoping
    hid it whenever the project had any note above the floor. The project is
    still preferred, so another repo's memory wins only when clearly better."""
    cfg = _cfg()
    budget = int(cfg["max_block_chars"])
    try:
        import cairn.bridge as _bridge
        from cairn.project_scope import resolve_project
        from cairn.server import context_handlers as _ctx

        project = resolve_project(payload.get("cwd") or payload.get("project") or "")
        pkt = _ctx.build_context_packet(
            _bridge._get_store(),
            task=task,
            scope={"project": project or None, "session_id": payload.get("session_id") or None},
            prefer_project=True,
            mode=mode,
            budget_tokens=max(120, budget // 4),
            include_receipt=False,
            min_seed_relevance=float(cfg["relevance_floor"]),
            event_types=event_types,
            min_seed_match=float(cfg.get("match_floor", _DEFAULTS["match_floor"])),
            ranked=True,
        )
        try:
            from cairn.telemetry import track_context_packet
            track_context_packet(pkt.get("metrics"), surface="hook")
        except Exception:
            pass
        if not pkt.get("memories_used"):
            return ""
        block = _fit_block(pkt["packet_markdown"].splitlines(), budget)
        return block + _best_match_full_text(pkt, payload, cfg)
    except Exception as e:
        logger.debug("surface %s query failed: %s", mode, e)
        return ""


def _best_match_full_text(pkt: Dict[str, Any], payload: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """The full text of the packet's best match, when its match is strong and
    this session hasn't been given it yet. Empty otherwise."""
    top = next((r for r in pkt.get("candidate_receipts") or [] if r.get("render_rank") == 1), None)
    threshold = float(cfg.get("full_text_match", _DEFAULTS["full_text_match"]))
    if not top or top.get("match") is None or top["match"] < threshold:
        return ""
    session = str(payload.get("session_id") or "")
    given = _full_text_given.get(session, set())
    if top["id"] in given:
        return ""
    import cairn.bridge as _bridge
    node = _bridge._get_store().get_node(top["id"])
    content = (getattr(node, "content", "") or "").strip()
    if not content:
        return ""
    if session:
        if session not in _full_text_given and len(_full_text_given) >= _MAX_SESSION_ENTRIES:
            _full_text_given.pop(next(iter(_full_text_given)))
        _full_text_given.setdefault(session, set()).add(top["id"])
    cap = int(cfg.get("full_text_chars", _DEFAULTS["full_text_chars"]))
    text = content if len(content) <= cap else content[:cap].rstrip() + " [...]"
    return f"\n\nFull text of `{top['id'][:12]}` (best match):\n{text}"


def _do_surface_plan(payload: Dict[str, Any]) -> str:
    """PostToolUse on ExitPlanMode: the approved plan is the fullest statement
    of the work ahead, so it is the query. Same floor and rendering as
    prompt surfacing."""
    raw = payload.get("tool_input") or "{}"
    try:
        tool_input = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        tool_input = {}
    plan = str((tool_input or {}).get("plan") or "").strip()
    if len(plan.split()) < _MIN_PROMPT_WORDS:
        return ""
    return _surface_query(payload, task=plan[:_MAX_QUERY_CHARS * 2], mode="planning",
                          event_types=_PROMPT_SURFACE_TYPES)


def _capture_cfg() -> Dict[str, Any]:
    """The ``capture`` section of config.json."""
    try:
        data = json.loads((_cairn_home() / "config.json").read_text())
        return dict((data or {}).get("capture") or {})
    except Exception:
        return {}


def _count_edits(transcript_path: str) -> int:
    """File edits the session made, read from its transcript."""
    n = 0
    try:
        with open(transcript_path, errors="replace") as f:
            for line in f:
                if '"tool_use"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                content = ((entry.get("message") or {}).get("content")) or []
                if isinstance(content, list):
                    n += sum(1 for c in content if isinstance(c, dict)
                             and c.get("type") == "tool_use" and c.get("name") in _EDIT_TOOLS)
    except OSError:
        return 0
    return n


def _do_lessons_prompt(payload: Dict[str, Any]) -> str:
    """Stop hook: once per session that edited at least
    ``capture.lessons_min_edits`` files, ask the agent to propose edits to
    the repo's own docs for anything durable it learned. Returns the Stop
    hook's block decision as JSON, or "" to let the session stop.

    The repo, not the store, is where a later agent reliably reads a rule:
    CLAUDE.md is always loaded and docs are versioned and reviewed."""
    cap = _capture_cfg()
    if not cap.get("lessons_prompt", True) or payload.get("stop_hook_active"):
        return ""
    session = str(payload.get("session_id") or "")
    if not session or session in _lessons_prompted:
        return ""
    min_edits = int(cap.get("lessons_min_edits", _LESSONS_MIN_EDITS))
    if _count_edits(str(payload.get("transcript_path") or "")) < min_edits:
        return ""
    if len(_lessons_prompted) >= _MAX_SESSION_ENTRIES:
        _lessons_prompted.pop()
    _lessons_prompted.add(session)
    return json.dumps({"decision": "block", "reason": _LESSONS_REASON})


def _do_surface_prompt(payload: Dict[str, Any]) -> str:
    """UserPromptSubmit: recall what the store knows about the user's request.

    The prompt is the most direct statement of what the agent is about to
    need, so it is the query. Prompts that carry no information need (short
    acknowledgements, slash commands) are skipped without a query."""
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt or prompt.startswith("/") or len(prompt.split()) < _MIN_PROMPT_WORDS:
        return ""
    session = str(payload.get("session_id") or "")
    if session:
        if _last_prompt.get(session) == prompt:
            return ""
        if len(_last_prompt) >= _MAX_SESSION_ENTRIES:
            _last_prompt.pop(next(iter(_last_prompt)))
        _last_prompt[session] = prompt
    return _surface_query(payload, task=prompt[:_MAX_QUERY_CHARS], mode="command",
                          event_types=_PROMPT_SURFACE_TYPES)


def _error_signature(error: str) -> str:
    """The lines of a failure that say what went wrong, without the exit-code
    banner or the stack frames under them."""
    lines = [ln.strip() for ln in error.splitlines()
             if ln.strip() and not _EXIT_CODE_LINE_RE.match(ln)]
    hits = [ln for ln in lines if _ERROR_LINE_RE.search(ln)]
    picked = hits[:3] if hits else lines[-3:]
    return " ".join(picked)[:400]


_EXIT_CODE_TEXT_RE = re.compile(r"exit(?:ed with)?[ _]?code:?\s*(-?\d+)", re.IGNORECASE)


def _failure_text(payload: Dict[str, Any]) -> str:
    """The error text of a failed shell command, or "" if it succeeded.

    Claude Code sends ``error`` on PostToolUseFailure. Codex fires
    PostToolUse for every Bash call and reports the outcome only in
    ``tool_response``, whose shape is undocumented: a dict or JSON string with
    an exit code, or text containing "Exit code: N"."""
    if payload.get("error"):
        return str(payload["error"])
    resp = payload.get("tool_response")
    if resp is None:
        resp = payload.get("tool_output")
    if isinstance(resp, str):
        try:
            parsed = json.loads(resp)
            resp = parsed if isinstance(parsed, dict) else resp
        except Exception:
            pass
    if isinstance(resp, dict):
        meta = resp.get("metadata") if isinstance(resp.get("metadata"), dict) else {}
        code = next((c for c in (resp.get("exit_code"), resp.get("exitCode"), resp.get("returncode"),
                                 meta.get("exit_code")) if c is not None), None)
        try:
            failed = code is not None and int(code) != 0
        except (TypeError, ValueError):
            failed = False
        if not failed:
            return ""
        text = "\n".join(str(resp.get(k) or "") for k in ("stderr", "output", "stdout", "aggregated_output"))
        return text.strip() or f"exit code {code}"
    if isinstance(resp, str):
        m = _EXIT_CODE_TEXT_RE.search(resp)
        if m and int(m.group(1)) != 0:
            return resp
    return ""


def _do_surface_error(payload: Dict[str, Any]) -> str:
    """A failed shell command: recall known fixes for this failure."""
    if payload.get("tool_name") != "Bash" or payload.get("is_interrupt"):
        return ""
    signature = _error_signature(_failure_text(payload))
    if not signature:
        return ""

    key = f"{payload.get('session_id') or ''}|{re.sub(r'[0-9]+', '#', signature)}"
    now = time.monotonic()
    prev = _last_error_surfaced.get(key)
    if prev is not None and now - prev < _ERROR_DEBOUNCE_S:
        return ""
    if len(_last_error_surfaced) >= _MAX_DEBOUNCE_ENTRIES:
        del _last_error_surfaced[min(_last_error_surfaced, key=_last_error_surfaced.get)]
    _last_error_surfaced[key] = now

    command = ""
    ti = payload.get("tool_input")
    if isinstance(ti, str):
        try:
            ti = json.loads(ti)
        except Exception:
            ti = {}
    if isinstance(ti, dict):
        command = str(ti.get("command") or "").split("\n", 1)[0][:120]
    task = f"{signature} {command}".strip()
    return _surface_query(payload, task=task, mode="debug", event_types=_ERROR_SURFACE_TYPES)


# --------------------------------------------------------------------------
# Pre-compaction capture: snapshot the session into a memory BEFORE Claude
# Code compresses its context away. This is the write-path safety net — since
# per-message auto-capture was removed for latency reasons, memory creation
# otherwise depends entirely on the agent remembering to call cairn_store.
# Compaction is rare (unlike per-message hooks), and the LLM digest runs in a
# background task so the hook returns immediately.
# --------------------------------------------------------------------------

_TRANSCRIPT_TAIL_CHARS = 16000

# Keep references so background capture tasks aren't garbage-collected.
_bg_futures: set = set()


def _transcript_tail(transcript_path: str, max_chars: int = _TRANSCRIPT_TAIL_CHARS) -> str:
    """Extract the conversational tail (user prompts + assistant prose) from a
    Claude Code transcript JSONL. Thinking blocks, tool calls, and tool
    results are excluded — they're volume, not session knowledge."""
    parts: list = []
    try:
        with open(transcript_path, "r", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                role = d.get("type")
                if role not in ("user", "assistant"):
                    continue
                content = (d.get("message") or {}).get("content")
                texts: list = []
                if isinstance(content, str):
                    texts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            texts.append(block.get("text", ""))
                if texts:
                    tag = "USER" if role == "user" else "ASSISTANT"
                    parts.append(f"[{tag}] " + " ".join(t for t in texts if t))
    except OSError as e:
        logger.debug("pre_compact: cannot read transcript %s: %s", transcript_path, e)
        return ""
    text = "\n".join(parts)
    return text[-max_chars:] if len(text) > max_chars else text


_COMPACT_SYSTEM_PROMPT = (
    "You are the memory layer of an engineering assistant. The following is "
    "the tail of a coding session that is about to be compressed. Write a "
    "dense session digest capturing what would otherwise be lost: what was "
    "worked on, decisions made and why, problems found with root causes, and "
    "unfinished threads / next steps. Preserve concrete identifiers (files, "
    "PRs, branches, error messages). 200 words maximum, no preamble."
)


def _do_compact_capture(payload: Dict[str, Any], source: str = "pre-compact") -> None:
    """Background worker: digest the transcript tail and store it. All
    failures are logged and swallowed — capture is best-effort by design.

    *source* tags the stored digest ("pre-compact" or "session-end") so
    residual duplicates between the two capture points stay diagnosable.
    """
    try:
        transcript_path = payload.get("transcript_path") or ""
        try:
            size = os.path.getsize(transcript_path)
        except OSError:
            size = 0
        seen = _digested_transcripts.get(transcript_path)
        if seen is not None and size - seen[0] < _DIGEST_MIN_NEW_BYTES:
            logger.debug("%s: transcript unchanged since its last digest, skipping", source)
            return
        tail = _transcript_tail(transcript_path)
        if len(tail) < 500:
            logger.debug("pre_compact: transcript tail too small, skipping")
            return
        import cairn.llm as _llm
        digest = _llm.llm_complete(
            tail, _COMPACT_SYSTEM_PROMPT,
            max_tokens=3000, temperature=0.2, timeout=60.0, model_tier="fast",
        )
        if not (digest or "").strip():
            logger.debug("pre_compact: empty digest, skipping store")
            return
        if len(_digested_transcripts) >= _MAX_DIGESTED_TRANSCRIPTS:
            oldest = min(_digested_transcripts, key=lambda k: _digested_transcripts[k][1])
            del _digested_transcripts[oldest]
        _digested_transcripts[transcript_path] = (size, time.monotonic())
        import cairn.bridge as _bridge
        store = _bridge._get_store()
        store.store(
            content=digest.strip(),
            metadata={
                "event_type": "session_summary",
                "project": payload.get("project") or payload.get("cwd") or "",
                "tags": [source, "session-capture"],
                "compact_trigger": payload.get("trigger", ""),
            },
            session_id=payload.get("session_id") or None,
        )
        logger.info("pre_compact: session digest stored (%d chars)", len(digest))
    except Exception as e:
        logger.debug("pre_compact capture failed: %s", e)


def _do_session_end(payload: Dict[str, Any]) -> None:
    """Session-end worker: distill the session's trajectory into a reusable
    skill_template (quality-gated inside distill_trajectory) and store a
    final session digest. Fail-open — a session ending must never block."""
    session_id = payload.get("session_id") or ""
    if session_id:
        try:
            import cairn.bridge as _bridge
            _bridge.distill_trajectory(session_id)
        except Exception as e:
            logger.debug("session_end distill failed: %s", e)
    if not _session_digests_enabled():
        return
    try:
        _do_compact_capture(payload, source="session-end")
    except Exception as e:
        logger.debug("session_end digest failed: %s", e)


async def _dispatch(hook: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Route one hook to its handler."""
    if hook == "session_end":
        # Fire-and-forget, same shape as pre_compact_capture below.
        try:
            loop = asyncio.get_running_loop()
            from cairn.server.mcp_server import _SQLITE_EXECUTOR
            fut = loop.run_in_executor(_SQLITE_EXECUTOR, _do_session_end, payload)
            _bg_futures.add(fut)
            fut.add_done_callback(_bg_futures.discard)
        except Exception as e:
            logger.debug("session_end dispatch failed: %s", e)
        return {"output": "", "exit_code": 0}
    if hook == "pre_compact_capture":
        if not _session_digests_enabled():
            return {"output": "", "exit_code": 0}
        # Fire-and-forget: compaction is blocked on this hook returning, so
        # the digest+store runs in the executor and we answer immediately.
        try:
            loop = asyncio.get_running_loop()
            from cairn.server.mcp_server import _SQLITE_EXECUTOR
            fut = loop.run_in_executor(_SQLITE_EXECUTOR, _do_compact_capture, payload)
            _bg_futures.add(fut)
            fut.add_done_callback(_bg_futures.discard)
        except Exception as e:
            logger.debug("pre_compact dispatch failed: %s", e)
        return {"output": "", "exit_code": 0}
    if hook == "lessons_prompt":
        # Not under the surfacing budget: a late answer would be handed to the
        # session's next surfacing call, and this one is a Stop decision.
        try:
            loop = asyncio.get_running_loop()
            from cairn.server.mcp_server import _SQLITE_EXECUTOR
            out = await loop.run_in_executor(_SQLITE_EXECUTOR, _do_lessons_prompt, payload)
        except Exception as e:
            logger.debug("lessons_prompt failed: %s", e)
            out = ""
        return {"output": out or "", "exit_code": 0}
    worker_name = _SURFACE_WORKERS.get(hook)
    if worker_name is None:
        return {"output": "", "exit_code": 0}
    try:
        block = await _surface_within_budget(payload, globals()[worker_name])
    except Exception as e:  # never propagate to the session
        logger.debug("%s failed: %s", hook, e)
        block = ""
    session = str(payload.get("session_id") or "")
    if payload.get("defer") and block and session:
        # The client cannot inject on this event; hold for its next prompt call.
        if len(_pending_context) >= _MAX_SESSION_ENTRIES:
            _pending_context.pop(next(iter(_pending_context)))
        _pending_context[session] = block
        block = ""
    if hook == "surface_prompt" and session:
        held = _pending_context.pop(session, "")
        block = "\n".join(part for part in (held, block) if part)
    return {"output": block or "", "exit_code": 0}


# Hook name -> synchronous worker (looked up by name at dispatch time).
_SURFACE_WORKERS = {
    "surface_memories": "_do_surface",
    "surface_prompt": "_do_surface_prompt",
    "surface_error": "_do_surface_error",
    "surface_plan": "_do_surface_plan",
}


def _collect_late_block(key: str) -> str:
    """Take the block of an earlier call for this session that overran its budget."""
    pending = _late_surfacing.get(key)
    if pending is None or not pending.done():
        return ""
    del _late_surfacing[key]
    try:
        return pending.result() or ""
    except Exception:
        return ""


async def _surface_within_budget(payload: Dict[str, Any], worker=None) -> str:
    """Run surfacing in the DB executor, but never keep the edit waiting past
    ``surface.budget_ms``. The executor is shared with stores, maintenance and
    LLM-backed jobs, and the embedder reloads after idling, so a call can take
    seconds through no fault of its own. An overrun answers empty now and its
    block is delivered with the same session's next call."""
    loop = asyncio.get_running_loop()
    from cairn.server.mcp_server import _SQLITE_EXECUTOR

    key = str(payload.get("session_id") or payload.get("project") or "")
    late = _collect_late_block(key)
    budget_s = float(_cfg().get("budget_ms", 0) or 0) / 1000.0

    def _run() -> str:
        from cairn.reranker import time_limit

        # Half the budget, so there is time left to answer without a rerank.
        with time_limit(budget_s / 2) if budget_s > 0 else contextlib.nullcontext():
            return (worker or _do_surface)(payload)

    future = loop.run_in_executor(_SQLITE_EXECUTOR, _run)
    if budget_s <= 0:
        block = await future
    else:
        try:
            block = await asyncio.wait_for(asyncio.shield(future), timeout=budget_s)
        except asyncio.TimeoutError:
            block = ""
            future.add_done_callback(lambda f: f.exception())  # never "exception was never retrieved"
            if key and key not in _late_surfacing:
                for stale in [k for k, f in _late_surfacing.items() if f.done()][: max(
                        0, len(_late_surfacing) - _MAX_LATE_SURFACING + 1)]:
                    del _late_surfacing[stale]
                if len(_late_surfacing) < _MAX_LATE_SURFACING:
                    _late_surfacing[key] = future
            logger.info("surface_memories exceeded its %.0f ms budget; block deferred", budget_s * 1000)
    return "\n".join(part for part in (late, block) if part)


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Serve one client connection. The client sends a JSON request then
    half-closes; we reply with JSON and close (EOF signals end-of-response)."""
    try:
        data = await reader.read()  # client SHUT_WR → read to EOF
        if not data:
            return  # watchdog probe / empty connection — silent no-op
        try:
            req = json.loads(data.decode("utf-8"))
        except Exception:
            writer.write(json.dumps({"output": "", "exit_code": 0}).encode("utf-8"))
            return

        payload = {k: v for k, v in req.items() if k not in ("hook", "hooks")}
        if req.get("hooks"):  # batch form
            results = [await _dispatch(h, payload) for h in req["hooks"]]
            resp: Dict[str, Any] = {"results": results}
        else:
            resp = await _dispatch(req.get("hook", ""), payload)
        writer.write(json.dumps(resp).encode("utf-8"))
    except Exception as e:
        logger.debug("hook connection error: %s", e)
        try:
            writer.write(json.dumps({"output": "", "exit_code": 0}).encode("utf-8"))
        except Exception:
            pass
    finally:
        try:
            await writer.drain()
        except Exception:
            pass
        try:
            writer.close()
        except Exception:
            pass


async def _socket_is_responsive() -> bool:
    """Return whether the shared hook socket currently has a live listener."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(path=str(SOCK_PATH)), timeout=0.5
        )
        writer.close()
        await writer.wait_closed()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


def _owns_socket_path() -> bool:
    """Return whether ``SOCK_PATH`` still names the socket this process bound."""
    if _bound_inode is None:
        return False
    try:
        st = SOCK_PATH.stat()
        return (st.st_dev, st.st_ino) == _bound_inode
    except OSError:
        return False


async def start_hook_server() -> "asyncio.AbstractServer | None":
    """Create (or return the existing, healthy) Unix-socket hook server.

    Only one of the independent stdio MCP processes owns the shared socket.
    Siblings reuse a responsive listener, and a process that loses the bind
    race fails open because hook dispatch is optional to the MCP transport.

    Self-healing: if the socket path is stale or was unlinked externally, the
    cached server is closed and this process attempts to bind a fresh socket.
    """
    global _server, _bound_inode
    if _server is not None:
        if _owns_socket_path() and await _socket_is_responsive():
            return _server  # healthy — idempotent no-op
        old, _server = _server, None
        _bound_inode = None
        old.close()
        try:
            await old.wait_closed()
        except Exception:
            pass

    SOCK_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if SOCK_PATH.exists():
        if await _socket_is_responsive():
            logger.debug("Using hook socket owned by a sibling process at %s", SOCK_PATH)
            return None
        try:
            SOCK_PATH.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Cannot remove stale hook socket at %s: %s", SOCK_PATH, exc)
            return None

    try:
        _server = await asyncio.start_unix_server(_handle, path=str(SOCK_PATH))
    except OSError as exc:
        if await _socket_is_responsive():
            logger.debug("Lost hook socket bind race to a sibling process at %s", SOCK_PATH)
        else:
            logger.warning("Cannot start optional hook server at %s: %s", SOCK_PATH, exc)
        _server = None
        return None

    try:
        SOCK_PATH.chmod(0o600)
    except OSError:
        pass
    try:
        st = SOCK_PATH.stat()
        _bound_inode = (st.st_dev, st.st_ino)
    except OSError:
        _bound_inode = None
    logger.info("Cairn hook server listening at %s", SOCK_PATH)
    return _server


async def stop_hook_server(_legacy_server: object = None) -> None:
    """Close the hook server and remove its socket.

    Accepts (and ignores) one positional argument: mcp_server.py's shutdown
    paths historically pass the server handle returned by start_hook_server.
    """
    global _server, _bound_inode
    if _server is not None:
        _server.close()
        try:
            await _server.wait_closed()
        except Exception:
            pass
        _server = None
    try:
        if _bound_inode is not None and SOCK_PATH.exists():
            st = SOCK_PATH.stat()
            if (st.st_dev, st.st_ino) == _bound_inode:
                SOCK_PATH.unlink()
    except OSError:
        pass
    _bound_inode = None
