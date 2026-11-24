"""cairn_store can be told which fields every memory must carry.

A tagging contract kept only in the agent's prompt is kept most of the time.
The rest of the time the store accepted the memory anyway: 13 decisions
went in through batch mode with tags only — no event type, and the daemon's
cwd ("/") as their project — so no scoped query could ever return them.
"""
import json

import pytest

from cairn.server.handlers import HANDLERS


@pytest.fixture(autouse=True)
def _reset_bridge(tmp_cairn_dir):
    from cairn.bridge import reset_memory
    reset_memory()
    yield
    reset_memory()


def _require(tmp_cairn_dir, *fields):
    (tmp_cairn_dir / "config.json").write_text(json.dumps({"store": {"require": list(fields)}}))


def _text(result):
    return result["content"][0]["text"]


def _count():
    from cairn.bridge import _get_store
    return _get_store()._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]


COMPLETE = {
    "content": "Decision: the product is free during the closed beta.",
    "event_type": "decision", "project": "acme-api", "entity_id": "acme",
    "metadata": {"tags": ["subscription"]},
}


@pytest.mark.asyncio
async def test_nothing_is_required_by_default():
    result = await HANDLERS["cairn_store"]({"content": "A note with no scope at all."})
    assert not result.get("isError")


@pytest.mark.asyncio
async def test_store_missing_required_fields_is_rejected_and_says_which(tmp_cairn_dir):
    _require(tmp_cairn_dir, "project", "entity_id", "tags")
    result = await HANDLERS["cairn_store"]({
        "content": COMPLETE["content"], "event_type": "decision", "entity_id": "acme"})
    assert result.get("isError")
    message = _text(result)
    assert "project" in message and "tags" in message
    assert "entity_id" not in message.split("Missing:")[1].split(".")[0]
    assert _count() == 0


@pytest.mark.asyncio
async def test_complete_store_is_accepted(tmp_cairn_dir):
    _require(tmp_cairn_dir, "project", "entity_id", "tags", "event_type")
    result = await HANDLERS["cairn_store"](dict(COMPLETE))
    assert not result.get("isError"), _text(result)
    assert _count() == 1


@pytest.mark.asyncio
async def test_fields_given_inside_metadata_count(tmp_cairn_dir):
    _require(tmp_cairn_dir, "project", "entity_id", "tags")
    result = await HANDLERS["cairn_store"]({
        "content": COMPLETE["content"], "event_type": "decision",
        "metadata": {"project": "acme-api", "entity_id": "acme", "tags": ["subscription"]}})
    assert not result.get("isError"), _text(result)


@pytest.mark.asyncio
async def test_batch_with_an_incomplete_item_is_rejected_whole(tmp_cairn_dir):
    _require(tmp_cairn_dir, "project", "entity_id", "tags")
    good = {"content": COMPLETE["content"], "metadata": {
        "event_type": "decision", "project": "acme-api", "entity_id": "acme", "tags": ["subscription"]}}
    bad = {"content": "API modules: billing must not import catalog types.",
           "metadata": {"tags": ["architecture"]}}
    result = await HANDLERS["cairn_store"]({"items": [good, bad]})
    assert result.get("isError")
    assert "items[1]" in _text(result)
    assert _count() == 0


@pytest.mark.asyncio
async def test_batch_items_never_store_a_null_event_type_or_root_project():
    """No requirements configured: the item is accepted, but as a typed memory
    with no project — not as an untyped row scoped to the daemon's cwd."""
    from cairn.bridge import _get_store
    result = await HANDLERS["cairn_store"]({"items": [
        {"content": "Summary cards are produced by the insights service.",
         "metadata": {"tags": ["llm"]}},
        {"content": "Every non-draft API pull request gets auto-merge.",
         "event_type": "decision", "project": "api-server", "entity_id": "acme",
         "metadata": {"tags": ["ci"]}},
    ]})
    assert not result.get("isError"), _text(result)
    rows = _get_store()._conn.execute(
        "SELECT event_type, project, entity_id FROM memories ORDER BY id").fetchall()
    assert rows[0][0] == "memory" and rows[0][1] != "/"
    assert tuple(rows[1]) == ("decision", "api-server", "acme")
