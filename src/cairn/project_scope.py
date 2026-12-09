"""Canonical project identity: one slug per repository.

Memories are scoped by a short project *slug* ("acme-web"). Hooks and
stdio servers only know a working directory, and a linked worktree's directory
name ("sparrow") says nothing about the repo it belongs to. Comparing the
two as raw strings silently drops every slug-tagged memory from path-scoped
retrieval — ambient surfacing then shows only unscoped rows. Every entry point
that accepts a project (hook payloads, store(), MCP scope arguments) funnels
it through :func:`resolve_project` so both sides of a scope comparison are the
same kind of value.

Resolution order for a filesystem path:

1. Find the repository root. A linked worktree rolls up to its main checkout
   (read from ``.git`` / ``commondir`` — no subprocess, safe on the hook path).
2. ``projects.paths`` in ``$CAIRN_HOME/config.json`` maps a root to a slug::

       {"projects": {"paths": {"~/src/Fleet": "fleet-android"},
                     "aliases": {"fleet-ios": "fleet-ios"}}}

3. Otherwise the slug is the root directory's lower-cased name.

A value that is not a path is already a slug; only ``projects.aliases``
applies. The filesystem root and the home directory are not projects and
resolve to ``""``.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Dict, Optional, Tuple

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_CACHE_MAX = 1024

_lock = threading.Lock()
_config_cache: Tuple[Optional[Path], float, Dict[str, str], Dict[str, str]] = (None, -1.0, {}, {})
_resolve_cache: Dict[Tuple[str, float], str] = {}


def _cairn_home() -> Path:
    return Path(os.environ.get("CAIRN_HOME", str(Path.home() / ".cairn")))


def _real(path: str) -> str:
    """Symlink-free absolute form of *path* (works for paths that no longer exist)."""
    try:
        return str(Path(os.path.expanduser(path)).resolve())
    except (OSError, RuntimeError):
        return os.path.abspath(os.path.expanduser(path))


def _load_config() -> Tuple[float, Dict[str, str], Dict[str, str]]:
    """Return (mtime, {real_root: slug}, {alias: slug}); re-read only when the file changes."""
    global _config_cache
    path = _cairn_home() / "config.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    with _lock:
        if _config_cache[0] == path and _config_cache[1] == mtime:
            return mtime, _config_cache[2], _config_cache[3]
    paths: Dict[str, str] = {}
    aliases: Dict[str, str] = {}
    if mtime:
        try:
            section = (json.loads(path.read_text()) or {}).get("projects") or {}
            for raw, slug in (section.get("paths") or {}).items():
                if isinstance(raw, str) and isinstance(slug, str) and slug.strip():
                    paths[_real(raw)] = slug.strip()
            for alias, slug in (section.get("aliases") or {}).items():
                if isinstance(alias, str) and isinstance(slug, str) and slug.strip():
                    aliases[alias.strip()] = slug.strip()
        except (OSError, ValueError, AttributeError):
            paths, aliases = {}, {}
    with _lock:
        _config_cache = (path, mtime, paths, aliases)
        _resolve_cache.clear()
    return mtime, paths, aliases


def is_path_like(value: str) -> bool:
    """True for filesystem paths; False for slugs (including ``org/repo`` style)."""
    return value.startswith(("/", "~", "./", "../", "\\")) or value in (".", "..") \
        or bool(_WINDOWS_DRIVE_RE.match(value))


def find_repo_root(path: str) -> Optional[str]:
    """Root of the git repository containing *path* (a linked worktree resolves
    to its main checkout), or ``None`` when *path* is not inside a repository."""
    start = Path(_real(path))
    for directory in (start, *start.parents):
        git = directory / ".git"
        try:
            if git.is_dir():
                return str(directory)
            if not git.is_file():
                continue
            text = git.read_text().strip()
        except OSError:
            continue
        if not text.startswith("gitdir:"):
            return str(directory)
        gitdir = Path(text[len("gitdir:"):].strip())
        if not gitdir.is_absolute():
            gitdir = directory / gitdir
        try:
            common = (gitdir / "commondir").read_text().strip()
        except OSError:
            return str(directory)  # submodule: its own directory is the root
        common_dir = Path(common)
        if not common_dir.is_absolute():
            common_dir = gitdir / common_dir
        common_dir = Path(_real(str(common_dir)))
        return str(common_dir.parent if common_dir.name == ".git" else common_dir)
    return None


def repo_root(path: str) -> str:
    """Like :func:`find_repo_root`, but a path outside any repository is its own root."""
    return find_repo_root(path) or _real(path)


def is_within(path: str, directory: str) -> bool:
    """True when *path* is *directory* or lies beneath it (symlinks resolved)."""
    if not path or not directory:
        return False
    child, parent = _real(path), _real(directory).rstrip(os.sep)
    return child == parent or child.startswith(parent + os.sep)


def _slug_from_root(root: str, paths: Dict[str, str], aliases: Dict[str, str]) -> str:
    if root in (os.sep, _real("~")):
        return ""
    slug = paths.get(root)
    if slug:
        return slug
    # A configured root also claims everything beneath it (a deleted worktree
    # or a nested non-git directory can no longer be walked back to its repo).
    for configured in sorted(paths, key=len, reverse=True):
        if root.startswith(configured.rstrip(os.sep) + os.sep):
            return paths[configured]
    name = os.path.basename(root.rstrip(os.sep)).strip().lower().replace(" ", "-")
    return aliases.get(name, name)


def resolve_project(value: Optional[str]) -> str:
    """Canonical slug for a project slug or filesystem path ("" when there is none)."""
    raw = (value or "").strip()
    if not raw:
        return ""
    mtime, paths, aliases = _load_config()
    key = (raw, mtime)
    with _lock:
        cached = _resolve_cache.get(key)
    if cached is not None:
        return cached
    if is_path_like(raw):
        slug = _slug_from_root(repo_root(raw), paths, aliases)
    else:
        slug = aliases.get(raw, raw)
    with _lock:
        if len(_resolve_cache) >= _CACHE_MAX:
            _resolve_cache.clear()
        _resolve_cache[key] = slug
    return slug


def scope_filter(value: Optional[str]) -> str:
    """The value a query's ``project`` argument is matched against.

    The canonical slug of *value* (a slug or a path, see :func:`resolve_project`),
    lower-cased because stored slugs are compared case-insensitively. ``""``
    means no project filter: nothing was given, or it names no project (the
    filesystem root, the home directory).
    """
    return resolve_project(value).lower()


def scope_kwargs(project: Optional[str], entity_id: Optional[str]) -> Dict[str, str]:
    """Hard-scope keyword arguments for the store's listing methods
    (``get_by_type``, ``get_recent``, ``get_timeline`` ...): ``project=<slug>``
    and ``entity_id=<id>`` for whichever was given. Empty when neither was, so
    an unscoped call reaches the store unchanged."""
    kwargs: Dict[str, str] = {}
    slug = scope_filter(project)
    if slug:
        kwargs["project"] = slug
    if entity_id:
        kwargs["entity_id"] = entity_id
    return kwargs


def same_project(a: Optional[str], b: Optional[str]) -> bool:
    """True when two project values (slug or path, either side) name one project.
    Two unscoped values match each other; scoped never matches unscoped."""
    return resolve_project(a) == resolve_project(b)


def reset_cache() -> None:
    """Forget cached config and resolutions (tests, config edits made in-process)."""
    global _config_cache
    with _lock:
        _config_cache = (None, -1.0, {}, {})
        _resolve_cache.clear()
