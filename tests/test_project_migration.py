"""Schema v17: legacy path-valued projects become slugs."""
import json
import sqlite3

from cairn.schema import SCHEMA_VERSION, normalize_project_values
from cairn.sqlite_store import SQLiteStore


def _project(store, node_id):
    row = store._conn.execute(
        "SELECT project, metadata FROM memories WHERE node_id = ?", (node_id,)
    ).fetchone()
    return row[0], json.loads(row[1]).get("project")


def _force_legacy_project(store, node_id, raw):
    """Write the row the way pre-2.3 versions did: the caller's raw value."""
    with store._lock:
        store._conn.execute(
            "UPDATE memories SET project = ?, metadata = json_set(metadata, '$.project', ?) "
            "WHERE node_id = ?", (raw, raw, node_id),
        )
        store._commit()


def test_store_writes_the_slug_for_a_checkout_path(tmp_cairn_dir, tmp_path):
    repo = tmp_path / "acme-web"
    (repo / ".git").mkdir(parents=True)
    store = SQLiteStore(db_path=tmp_cairn_dir / "t.db")
    try:
        node = store.store(content="This repository covers the web client only.",
                           metadata={"event_type": "user_preference", "project": str(repo)})
        assert _project(store, node) == ("acme-web", "acme-web")
    finally:
        store.close()


def test_daemon_root_cwd_is_not_a_project(tmp_cairn_dir, monkeypatch):
    """A launchd daemon's cwd is "/"; an unscoped store must not become project "/"."""
    monkeypatch.setattr("cairn.sqlite_store._store.os.getcwd", lambda: "/")
    store = SQLiteStore(db_path=tmp_cairn_dir / "t.db")
    try:
        node = store.store(content="Decision: the product is free during the closed beta.",
                           metadata={"event_type": "decision"})
        assert _project(store, node) == (None, None)
    finally:
        store.close()


def test_migration_rewrites_legacy_paths_and_root(tmp_cairn_dir, tmp_path):
    repo = tmp_path / "agent-runner"
    (repo / ".git").mkdir(parents=True)
    db = tmp_cairn_dir / "t.db"
    store = SQLiteStore(db_path=db)
    try:
        by_path = store.store(content="Completion signal flow, full trace.",
                              metadata={"event_type": "decision", "project": "placeholder-a"})
        by_root = store.store(content="API modules: billing must not import catalog.",
                              metadata={"event_type": "decision", "project": "placeholder-b"})
        by_slug = store.store(content="Merge queue batching was reverted.",
                              metadata={"event_type": "decision", "project": "fleet-android"})
        _force_legacy_project(store, by_path, str(repo))
        _force_legacy_project(store, by_root, "/")
        with store._lock:
            store._conn.execute("UPDATE schema_version SET version = 16")
            store._commit()
    finally:
        store.close()

    reopened = SQLiteStore(db_path=db)  # opening runs pending migrations
    try:
        assert _project(reopened, by_path) == ("agent-runner", "agent-runner")
        assert _project(reopened, by_root) == (None, None)
        assert _project(reopened, by_slug) == ("fleet-android", "fleet-android")
        version = reopened._conn.execute("SELECT version FROM schema_version").fetchone()[0]
        assert version == SCHEMA_VERSION >= 17  # later migrations ran too
    finally:
        reopened.close()


def test_normalize_is_idempotent_and_safe_on_an_empty_database():
    conn = sqlite3.connect(":memory:")
    assert normalize_project_values(conn) == 0
