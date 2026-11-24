"""The caller's tags are the caller's: machine-extracted terms live beside them.

Auto-tagging merged up to 20 extracted terms (file paths, tool names, stray
tokens like "both" / "right") into ``metadata.tags``, sorted the lot
alphabetically and truncated. A controlled vocabulary of 1-4 tags came back as
~15, and a tag late in the alphabet ("ui", "testing") could be cut entirely —
after which ``filter_tags`` silently missed the memory.
"""
import json
import re

import pytest

CONTENT = (
    "Decision: the billing ui gate ships behind a flag. Files touched: "
    "/app/billing/gate.py /app/billing/alerts.py /app/billing/budget.py /app/billing/cache.py "
    "/app/billing/delta.py /app/billing/export.py /app/billing/filter.py /app/billing/grant.py "
    "/app/billing/hooks.py /app/billing/index.py /app/billing/jobs.py /app/billing/keys.py "
    "/app/billing/limits.py /app/billing/meter.py. Uses python, postgres, docker and redis; "
    "deploy via ci with kubernetes."
)


@pytest.fixture
def stored(_reset_bridge):
    from cairn.bridge import _get_store, auto_capture
    out = auto_capture(CONTENT, "decision", metadata={"tags": ["ui", "testing"]},
                       project="acme-web", entity_id="acme")
    node_id = re.search(r"mem-[0-9a-f]{12}", out).group(0)
    row = _get_store()._conn.execute(
        "SELECT metadata FROM memories WHERE node_id = ?", (node_id,)).fetchone()
    return node_id, json.loads(row[0])


def test_caller_tags_are_stored_exactly_as_given(stored):
    _, meta = stored
    assert meta["tags"] == ["ui", "testing"]


def test_extracted_terms_are_kept_separately(stored):
    _, meta = stored
    assert "python" in meta["auto_tags"]
    assert not set(meta["auto_tags"]) & {"ui", "testing"}


def test_filter_tags_finds_the_memory_by_a_caller_tag(stored):
    from cairn.bridge import query_structured
    node_id, _ = stored
    hits = query_structured("billing ui gate behind a flag", filter_tags=["ui"], limit=5)
    assert node_id in [h["id"] for h in hits]


def test_filter_tags_still_matches_extracted_terms(stored):
    """Existing callers that filter on an auto-extracted term keep working."""
    from cairn.bridge import query_structured
    node_id, _ = stored
    hits = query_structured("billing ui gate behind a flag", filter_tags=["python"], limit=5)
    assert node_id in [h["id"] for h in hits]
