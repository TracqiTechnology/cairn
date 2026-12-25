"""A cached query result must not outlive a write.

Queries run beside writes in the daemon. One that slips in while a write is
under way still reads the old rows, and used to cache them for up to five
minutes: the cache was cleared before the write, not after it.
"""
import pytest

ASK = "how often does the signing key rotate"


@pytest.fixture
def db(store, monkeypatch):
    monkeypatch.setenv("CAIRN_CROSS_ENCODER", "0")
    monkeypatch.setenv("CAIRN_SKIP_EMBEDDINGS", "1")
    return store


def _add(db, content):
    return db.store(content=content, metadata={"event_type": "decision"}, skip_inference=True)


def _found(db, query=ASK):
    return {r.id: r.content for r in db.query(query, limit=5)}


@pytest.mark.parametrize("write, is_current", [
    (lambda db, key, other: db.update_node(key, content="The signing key does rotate on friday"),
     lambda found, key: "friday" in found[key]),
    (lambda db, key, other: db.delete_node(key), lambda found, key: key not in found),
    (lambda db, key, other: db.mark_superseded(key, superseded_by=other),
     lambda found, key: key not in found),
    (lambda db, key, other: _add(db, "The signing key does rotate twice as often in staging"),
     lambda found, key: any("staging" in c for c in found.values())),
], ids=["update", "delete", "supersede", "store"])
def test_a_query_during_a_write_does_not_cache_the_old_rows(db, monkeypatch, write, is_current):
    key = _add(db, "The signing key does rotate every monday")
    other = _add(db, "Invoices are numbered per client and year")
    clear = db._invalidate_query_cache

    def clear_then_query(*args, **kwargs):
        clear(*args, **kwargs)
        _found(db)

    monkeypatch.setattr(db, "_invalidate_query_cache", clear_then_query)
    write(db, key, other)

    assert is_current(_found(db), key)


def test_a_compound_query_does_not_cache_a_memory_deleted_meanwhile(db, monkeypatch):
    monkeypatch.setattr(db, "_decompose_queries", True)
    compound = "how often does the signing key rotate and which client numbering do invoices use"
    assert len(db._decompose_query(compound)) == 2
    key = _add(db, "The signing key does rotate every monday")
    _add(db, "Invoices are numbered per client and year")
    query, calls = db.query, []

    def delete_before_the_second_part(text, **kwargs):
        calls.append(text)
        if len(calls) == 2:
            db.delete_node(key)
        return query(text, **kwargs)

    monkeypatch.setattr(db, "query", delete_before_the_second_part)
    query(compound, limit=5)
    assert len(calls) == 2
    monkeypatch.undo()
    monkeypatch.setattr(db, "_decompose_queries", True)

    assert key not in {r.id for r in db.query(compound, limit=5)}
