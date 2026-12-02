"""discover_connections must link memories in a store of the current
embedding dimension.

It unpacked every stored vector as 384 floats (bge-small) and skipped any
blob of another size. The store moved to gte-modernbert-base (768-d), so the
nightly link job scanned every recent memory and created no edges.
"""
import re

import pytest


def _vec(i: int, dim: int) -> list:
    # Nearly identical unit vectors: cosine similarity ~1.0 between all of them.
    v = [1.0] + [0.0] * (dim - 1)
    v[1 + i] = 0.01
    return v


@pytest.mark.usefixtures("_reset_bridge")
def test_links_memories_at_the_store_embedding_dimension():
    from cairn.bridge import _get_store, discover_connections
    from cairn.sqlite_store import EMBEDDING_DIM

    db = _get_store()
    if not db._vec_available:
        pytest.skip("sqlite-vec unavailable")
    assert EMBEDDING_DIM != 384, "this reproduces the non-384 case"

    texts = [
        "RoboRanch pool leaked leases when an Android emulator cleanup failed.",
        "A failed emulator cleanup kept the RoboRanch lease at release and at GC.",
        "RoboRanch lease leak: release must succeed even when cleanup fails.",
    ]
    for i, text in enumerate(texts):
        db.store(content=text, metadata={"event_type": "lesson_learned"},
                 embedding=_vec(i, EMBEDDING_DIM), skip_inference=True)

    report = discover_connections(lookback_hours=1, similarity_threshold=0.70)
    created = int(re.search(r"\*\*New edges:\*\* (\d+)", report).group(1))
    assert created > 0, report
    edges = db._conn.execute(
        "SELECT COUNT(*) FROM edges WHERE metadata LIKE '%discover_connections%'"
    ).fetchone()[0]
    assert edges == created


def _seed_cross_type(db, dim):
    """Four near-identical memories across two types, one type NULL in the
    event_type column (as older rows in real stores are)."""
    texts = [
        "Release the RoboRanch lease even when emulator cleanup fails.",
        "Emulator cleanup failure must not keep the RoboRanch lease.",
        "RoboRanch GC retained leases whose cleanup had failed.",
        "Failed Android cleanup leaked a RoboRanch lease past its TTL.",
    ]
    ids = [db.store(content=t, metadata={"event_type": "lesson_learned"},
                    embedding=_vec(i, dim), skip_inference=True) for i, t in enumerate(texts)]
    db._conn.execute("UPDATE memories SET event_type = NULL WHERE node_id IN (?, ?)", (ids[2], ids[3]))
    db._conn.commit()
    return ids


@pytest.mark.usefixtures("_reset_bridge")
def test_rows_without_an_event_type_do_not_crash_the_job():
    from cairn.bridge import _get_store, discover_connections
    from cairn.sqlite_store import EMBEDDING_DIM

    db = _get_store()
    if not db._vec_available:
        pytest.skip("sqlite-vec unavailable")
    _seed_cross_type(db, EMBEDDING_DIM)
    report = discover_connections(lookback_hours=1, generate_insights=True)
    assert int(re.search(r"\*\*New edges:\*\* (\d+)", report).group(1)) > 0


@pytest.mark.usefixtures("_reset_bridge")
def test_no_insight_memories_unless_asked():
    """"Cross-cutting pattern: N connections discovered" memories restate
    edges; cairn cleanup archives them as noise. The nightly job links
    memories without writing them."""
    from cairn.bridge import _get_store, discover_connections
    from cairn.sqlite_store import EMBEDDING_DIM

    db = _get_store()
    if not db._vec_available:
        pytest.skip("sqlite-vec unavailable")
    _seed_cross_type(db, EMBEDDING_DIM)
    discover_connections(lookback_hours=1)
    insights = db._conn.execute(
        "SELECT COUNT(*) FROM memories WHERE content LIKE 'Cross-cutting pattern%'").fetchone()[0]
    assert insights == 0
