"""Compaction must not take a memory out of the scope it was stored in.

``compact()`` replaces a cluster of similar memories with one consolidated node.
It clustered across projects and stored the node without a project or entity.
Both are hard filters on ``cairn_query``, so the originals were superseded and
their replacement matched no scoped query: on 2026-12-20 and 2026-12-23 that hid
11 operator rulings, "tests must not run 2 or 3 times on CI" among them.
"""
import re

import pytest

from cairn.server.handlers import HANDLERS

RULING = (
    "Ruling 22 Dec 2026: tests must not run two or three times on CI after they already "
    "ran locally. One change gets one full test run, on its pull request. The merge queue "
    "must not rerun suites the pull request already passed, even when {branch} has moved."
)
_ID = re.compile(r"mem-[0-9a-f]{12}")


@pytest.fixture
def db(_reset_bridge, monkeypatch):
    monkeypatch.setenv("CAIRN_SKIP_EMBEDDINGS", "1")  # clustering is on words
    from cairn.bridge import _get_store

    return _get_store()


def _add(db, content, project, entity="acme", event_type="decision", **meta):
    nid = db.store(
        content=content,
        metadata={"event_type": event_type, **({"project": project} if project else {}), **meta},
        entity_id=entity, skip_inference=True,
    )
    if project is None:  # store() falls back to the working directory's repository
        db._conn.execute("UPDATE memories SET project = NULL WHERE node_id = ?", (nid,))
        db._conn.commit()
    return nid


def _compact(event_type="decision"):
    from cairn.bridge import compact

    return compact(event_type=event_type, similarity_threshold=0.5, min_cluster_size=2)


def _scopes(db, source):
    return db._conn.execute(
        "SELECT project, entity_id FROM memories WHERE json_extract(metadata, '$.source') = ?",
        (source,),
    ).fetchall()


async def _found(project, entity="acme"):
    result = await HANDLERS["cairn_query"](
        {"query": "tests must not run two or three times on CI merge queue",
         "project": project, "entity_id": entity})
    return set(_ID.findall(result["content"][0]["text"]))


async def test_the_same_ruling_in_two_projects_stays_visible_in_both(db):
    ios = _add(db, RULING.format(branch="main"), "acme-ios")
    android = _add(db, RULING.format(branch="master"), "acme-android")

    _compact()

    assert await _found("acme-ios") == {ios}
    assert await _found("acme-android") == {android}


async def test_a_consolidated_memory_keeps_its_project_and_entity(db):
    _add(db, RULING.format(branch="main"), "acme-ios")
    _add(db, RULING.format(branch="master"), "acme-ios")

    _compact()

    assert _scopes(db, "compaction") == [("acme-ios", "acme")]
    assert len(await _found("acme-ios")) == 1


def test_entities_are_not_merged(db):
    _add(db, RULING.format(branch="main"), "web", entity="acme")
    _add(db, RULING.format(branch="master"), "web", entity="globex")

    _compact()

    assert _scopes(db, "compaction") == []


def test_unscoped_memories_stay_unscoped(db, monkeypatch, tmp_path):
    """store() fills a missing project from the working directory. Compacting
    from inside a repository must not hand that repository unscoped memories."""
    _add(db, RULING.format(branch="main"), None, entity=None)
    _add(db, RULING.format(branch="master"), None, entity=None)
    repo = tmp_path / "some-repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)

    _compact()

    assert _scopes(db, "compaction") == [(None, None)]


def test_scoped_and_unscoped_memories_are_not_merged(db):
    _add(db, RULING.format(branch="main"), "acme-ios")
    _add(db, RULING.format(branch="master"), None, entity=None)

    _compact()

    assert _scopes(db, "compaction") == []


def test_insight_synthesis_keeps_scope(db):
    from cairn.bridge import synthesize_system_insights

    for project in ("acme-ios", "acme-web"):
        for branch in ("main", "master"):
            _add(db, RULING.format(branch=branch) + f" Applies to {project}.", project,
                 event_type="advisor_insight", category="system_insight")

    synthesize_system_insights(similarity_threshold=0.5, min_cluster_size=2, dry_run=False)

    assert sorted(_scopes(db, "insight_synthesis")) == [("acme-ios", "acme"), ("acme-web", "acme")]
