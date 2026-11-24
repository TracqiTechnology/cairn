"""A query must not be answered by a shortcut that skips the retrieval filters.

``_fast_path_lookup`` returned straight out of ``query()`` on a trigram match,
ordered by access_count, before the status and project filters ran — so an
archived row, or another project's row, could be the answer. Its sibling "hot
tier" seeded the 50 most-accessed memories into every query on word overlap
alone; with access counts bumped by ambient surfacing, that loop gave 9% of
the store 89% of all accesses. Both are gone.
"""
import pytest

from cairn.sqlite_store import SQLiteStore

LOCKED = "sqlite3.OperationalError database locked"


@pytest.fixture
def store(tmp_cairn_dir):
    s = SQLiteStore(db_path=tmp_cairn_dir / "t.db")
    yield s
    s.close()


def _make_popular(store, node_id, status=None):
    with store._lock:
        store._conn.execute(
            "UPDATE memories SET access_count = 5000 WHERE node_id = ?", (node_id,))
        if status:
            store._conn.execute(
                "UPDATE memories SET status = ? WHERE node_id = ?", (status, node_id))
        store._commit()
    store._invalidate_query_cache()


def test_archived_memory_is_not_returned(store):
    node = store.store(content=LOCKED, metadata={"event_type": "error_pattern", "project": "cairn"})
    _make_popular(store, node, status="archived")
    results = store.query(LOCKED, limit=5, use_cache=False)
    assert node not in [r.id for r in results]


def test_other_projects_memory_is_not_returned_for_a_scoped_query(store):
    node = store.store(content=LOCKED, metadata={"event_type": "error_pattern", "project": "api-server"})
    _make_popular(store, node)
    results = store.query(LOCKED, limit=5, use_cache=False, project_path="acme-web", scope="project")
    assert node not in [r.id for r in results]


def test_matching_memory_in_scope_is_still_found(store):
    node = store.store(content=LOCKED, metadata={"event_type": "error_pattern", "project": "acme-web"})
    results = store.query(LOCKED, limit=5, use_cache=False, project_path="acme-web", scope="project")
    assert node in [r.id for r in results]


def test_ambient_query_leaves_no_access_trace(store):
    node = store.store(content=LOCKED, metadata={"event_type": "error_pattern", "project": "acme-web"})
    before = store._conn.execute(
        "SELECT access_count, retrieval_count FROM memories WHERE node_id = ?", (node,)).fetchone()
    results = store.query(LOCKED, limit=5, use_cache=False, ambient=True)
    assert node in [r.id for r in results]
    after = store._conn.execute(
        "SELECT access_count, retrieval_count FROM memories WHERE node_id = ?", (node,)).fetchone()
    assert tuple(after) == tuple(before)
    assert store._conn.execute("SELECT COUNT(*) FROM query_log").fetchone()[0] == 0
    assert store.get_retrieval_context() == []
