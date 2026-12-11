"""A project given as a checkout path is stored as its slug, on every write path.

Skeleton Crew's Admiral and Captain sessions call
``cairn_store(project="/path/to/MxT", entity_id="tracqi")``. ``SQLiteStore.store``
resolved that path to the slug, but ``auto_capture`` then re-wrote the row with
``update_node(metadata=<the caller's metadata>)`` (observation compression, for
decisions, lessons, constraints ... of 150+ characters) and ``update_node``
copied the raw ``metadata["project"]`` into the ``project`` column. Every such
memory ended up keyed by a filesystem path that no scoped query matches
(``LOWER(project) = <slug>``), so the operator's rulings were invisible.
"""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from cairn import project_scope
from cairn.server.handlers import (
    handle_cairn_checkpoint,
    handle_cairn_query,
    handle_cairn_remind,
    handle_cairn_store,
)
from cairn.sqlite_store import SQLiteStore

_ID = re.compile(r"mem-[0-9a-f]{12}")

# 150+ characters: long enough that auto_capture compresses it to an observation
# and rewrites the row, which is how operator rulings reach the store.
RULING = (
    "Operator ruling: the beta lane may upload to TestFlight only from main. The keystore password "
    "rotates every ninety days and a feature branch must never reach the signing step."
)


@pytest.fixture(autouse=True)
def _fresh_scope_cache():
    project_scope.reset_cache()
    yield
    project_scope.reset_cache()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"},
    )


@pytest.fixture
def checkouts(tmp_path):
    """A main checkout ``MxT`` (slug ``mxt``) and a linked worktree ``sparrow``."""
    main = tmp_path / "Projects" / "MxT"
    main.mkdir(parents=True)
    _git(main, "init", "-q")
    (main / "README.md").write_text("x")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    worktree = tmp_path / "Worktrees" / "sparrow"
    worktree.parent.mkdir(parents=True)
    _git(main, "worktree", "add", "-q", str(worktree), "-b", "feature")
    return main, worktree


@pytest.fixture
def db(_reset_bridge):
    from cairn.bridge import _get_store

    return _get_store()


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _stored_id(result: dict) -> str:
    assert not result.get("isError"), _text(result)
    return _ID.search(_text(result)).group(0)


def _project_of(db, node_id):
    """(project column, metadata.project) of one memory."""
    row = db._conn.execute(
        "SELECT project, metadata FROM memories WHERE node_id = ?", (node_id,)
    ).fetchone()
    return row[0], json.loads(row[1]).get("project")


def _path_valued(db):
    return [r[0] for r in db._conn.execute(
        "SELECT project FROM memories WHERE project LIKE '/%' OR project LIKE '~%'")]


# ---------------------------------------------------------------------------
# The MCP path: cairn_store -> bridge.store -> auto_capture -> SQLiteStore
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("event_type", [
    "decision", "lesson_learned", "constraint", "error_pattern", "user_preference", "memory",
])
@pytest.mark.parametrize("which", ["main", "worktree"])
async def test_cairn_store_with_a_checkout_path_stores_the_slug(db, checkouts, event_type, which):
    main, worktree = checkouts
    path = main if which == "main" else worktree
    result = await handle_cairn_store({
        "content": RULING, "event_type": event_type, "project": str(path), "entity_id": "tracqi",
    })
    node_id = _stored_id(result)
    assert _project_of(db, node_id) == ("mxt", "mxt")
    assert _path_valued(db) == []


async def test_cairn_store_path_in_metadata_stores_the_slug(db, checkouts):
    main, _ = checkouts
    result = await handle_cairn_store({
        "content": RULING, "event_type": "decision", "metadata": {"project": str(main)},
    })
    assert _project_of(db, _stored_id(result)) == ("mxt", "mxt")


async def test_cairn_remember_alias_path_project_stores_the_slug(db, checkouts):
    from cairn.server.handlers import HANDLERS

    main, _ = checkouts
    result = await HANDLERS["cairn_remember"]({
        "text": RULING, "event_type": "user_preference", "project": str(main),
    })
    assert _project_of(db, _stored_id(result)) == ("mxt", "mxt")


async def test_batch_store_with_a_path_project_stores_the_slug(db, checkouts):
    main, worktree = checkouts
    result = await handle_cairn_store({"items": [
        {"content": RULING, "event_type": "decision", "project": str(main)},
        {"content": RULING + " Batch item two.", "event_type": "lesson_learned", "project": str(worktree)},
    ]})
    assert not result.get("isError"), _text(result)
    projects = {r[0] for r in db._conn.execute("SELECT project FROM memories")}
    assert projects == {"mxt"}


@pytest.mark.parametrize("scope", ["main", "worktree", "slug"])
async def test_scoped_query_by_path_finds_the_memory(db, checkouts, scope):
    main, worktree = checkouts
    stored = await handle_cairn_store({
        "content": RULING, "event_type": "decision", "project": str(main), "entity_id": "tracqi",
    })
    node_id = _stored_id(stored)
    project = {"main": str(main), "worktree": str(worktree), "slug": "mxt"}[scope]
    found = await handle_cairn_query({
        "query": "beta lane TestFlight keystore rotation", "project": project, "entity_id": "tracqi",
    })
    assert node_id in _text(found)


# ---------------------------------------------------------------------------
# Every other write that carries a project
# ---------------------------------------------------------------------------

async def test_checkpoint_with_a_path_project_stores_the_slug(db, checkouts):
    main, _ = checkouts
    result = await handle_cairn_checkpoint({
        "task_title": "Rotate the signing keystore",
        "progress": "keystore rotated",
        "next_steps": "update CI secrets",
        "project": str(main),
    })
    assert not result.get("isError"), _text(result)
    assert _path_valued(db) == []
    assert {r[0] for r in db._conn.execute("SELECT project FROM memories")} == {"mxt"}


async def test_reminder_with_a_path_project_stores_the_slug(db, checkouts):
    main, _ = checkouts
    result = await handle_cairn_remind({"text": "Rotate the keystore", "duration": "1d", "project": str(main)})
    assert not result.get("isError"), _text(result)
    assert _path_valued(db) == []
    assert {r[0] for r in db._conn.execute("SELECT project FROM memories")} == {"mxt"}


def test_update_node_with_a_path_project_stores_the_slug(db, checkouts):
    """The choke point itself: no ``update_node`` caller can write a path."""
    main, worktree = checkouts
    node_id = db.store(content=RULING, metadata={"event_type": "decision", "project": "mxt"})
    assert db.update_node(node_id, metadata={"event_type": "decision", "project": str(worktree)})
    assert _project_of(db, node_id) == ("mxt", "mxt")


def test_update_node_heals_a_legacy_path_row_it_rewrites(db, checkouts):
    """A row written before the fix still carries the path in its metadata; the
    next ordinary update (feedback, conflict flag, supersession) must not
    copy it back into the column."""
    main, _ = checkouts
    node_id = db.store(content=RULING, metadata={"event_type": "decision", "project": "mxt"})
    legacy = {"event_type": "decision", "project": str(main), "conflict_flags": []}
    with db._lock:
        db._conn.execute(
            "UPDATE memories SET project = ?, metadata = ? WHERE node_id = ?",
            (str(main), json.dumps(legacy), node_id),
        )
        db._commit()
    node = db.get_node(node_id)
    meta = dict(node.metadata)
    meta["conflict_flags"] = [{"reason": "x", "confidence": 0.5}]
    db.update_node(node_id, metadata=meta)
    assert _project_of(db, node_id) == ("mxt", "mxt")


def test_update_node_drops_a_project_that_is_not_one(db):
    """The filesystem root (a daemon's cwd) is not a project: store NULL, not "/"."""
    node_id = db.store(content=RULING, metadata={"event_type": "decision", "project": "mxt"})
    db.update_node(node_id, metadata={"event_type": "decision", "project": "/"})
    assert _project_of(db, node_id) == (None, None)


def test_update_node_keeps_a_slug_unchanged(tmp_cairn_dir):
    store = SQLiteStore(db_path=tmp_cairn_dir / "t.db")
    try:
        node_id = store.store(content=RULING, metadata={"event_type": "decision", "project": "billfold-web"})
        store.update_node(node_id, metadata={"event_type": "decision", "project": "billfold-web"})
        assert _project_of(store, node_id) == ("billfold-web", "billfold-web")
    finally:
        store.close()
