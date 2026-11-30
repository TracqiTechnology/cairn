"""Memory format: every memory carries a one-line summary that is what agents
see in surfaced blocks and query results; the full text is fetched by id.

Stored memories averaged ~1,000 characters and were truncated mid-sentence at
200 characters when rendered, so an agent paid for a fragment that rarely held
the point. A summary is written once, at store time, and rendering uses it.
"""
import asyncio
import re

import pytest

from cairn.memory_format import MAX_SUMMARY_CHARS, derive_summary, normalize_paths, summary_of


LONG = (
    "DragStar leaderboard fixes shipped as OBD2 PR #1594 (auto-merge armed). "
    "(1) Bug: unverified runs were offered for leaderboard submission because "
    "LeaderboardSubmissionUiState mapped a null persisted row straight to Eligible; "
    "the real 12-step rule ran only in SubmitRunToLeaderboardUseCase at tap time. "
) * 3


def test_short_content_is_its_own_summary():
    assert derive_summary("  Use   ripgrep,\nnot grep.  ") == "Use ripgrep, not grep."


def test_long_content_is_cut_at_a_sentence_or_word_boundary():
    s = derive_summary(LONG)
    assert len(s) <= MAX_SUMMARY_CHARS
    assert s.startswith("DragStar leaderboard fixes shipped as OBD2 PR #1594")
    assert s.endswith(".") or s.endswith("…")
    # A word-boundary cut never splits a word.
    if s.endswith("…"):
        assert LONG.startswith(s[:-1].rstrip())
        assert LONG[len(s[:-1].rstrip())] in " ,;:)"


def test_summary_of_prefers_stored_summary():
    assert summary_of(LONG, {"summary": "Unverified runs were submittable."}) == "Unverified runs were submittable."
    assert summary_of(LONG, {}) == derive_summary(LONG)
    assert summary_of(LONG, None) == derive_summary(LONG)


def test_normalize_paths():
    assert normalize_paths(["src/a.py", "", None, "src/a.py", " b/c.kt "]) == ["src/a.py", "b/c.kt"]
    assert normalize_paths("src/a.py") == ["src/a.py"]
    assert normalize_paths(None) == []


def test_store_writes_a_summary(store):
    nid = store.store(content=LONG, metadata={"event_type": "decision"})
    meta = store.get_node(nid).metadata
    assert meta["summary"] == derive_summary(LONG)


def test_store_keeps_a_caller_summary_and_caps_its_length(store):
    nid = store.store(content=LONG, metadata={"event_type": "decision", "summary": "x" * 500})
    assert len(store.get_node(nid).metadata["summary"]) <= MAX_SUMMARY_CHARS


def _text(resp):
    return resp["content"][0]["text"]


@pytest.mark.usefixtures("_reset_bridge")
def test_cairn_store_accepts_summary_and_paths():
    from cairn.bridge import _get_store
    from cairn.server.handlers import handle_cairn_store

    resp = asyncio.run(handle_cairn_store({
        "content": LONG,
        "event_type": "lesson_learned",
        "summary": "Leaderboard eligibility must use the 12-step rule, not a null row.",
        "paths": ["app/src/main/java/LeaderboardSubmissionUiState.kt"],
    }))
    nid = re.search(r"mem-[0-9a-f]+", _text(resp)).group(0)
    meta = _get_store().get_node(nid).metadata
    assert meta["summary"] == "Leaderboard eligibility must use the 12-step rule, not a null row."
    assert meta["paths"] == ["app/src/main/java/LeaderboardSubmissionUiState.kt"]


@pytest.mark.usefixtures("_reset_bridge")
def test_query_results_show_the_summary_not_a_truncated_body():
    from cairn.server.handlers import handle_cairn_query, handle_cairn_store

    asyncio.run(handle_cairn_store({
        "content": LONG, "event_type": "lesson_learned",
        "summary": "Leaderboard eligibility must use the 12-step rule.",
    }))
    out = _text(asyncio.run(handle_cairn_query({"query": "dragstar leaderboard unverified runs"})))
    assert "Leaderboard eligibility must use the 12-step rule." in out
    assert "LeaderboardSubmissionUiState mapped a null" not in out


@pytest.mark.usefixtures("_reset_bridge")
def test_query_by_id_prefix_returns_the_full_text():
    from cairn.server.handlers import handle_cairn_query, handle_cairn_store

    resp = asyncio.run(handle_cairn_store({"content": LONG, "event_type": "lesson_learned"}))
    nid = re.search(r"mem-[0-9a-f]+", _text(resp)).group(0)
    out = _text(asyncio.run(handle_cairn_query({"ids": [nid[:12]]})))
    assert LONG.strip() in out


def test_packet_renders_the_summary(store):
    from cairn.server.context_handlers import _render_context_packet

    item = {
        "id": "mem-0123456789ab", "content": LONG, "event_type": "lesson_learned",
        "metadata": {"summary": "Leaderboard eligibility must use the 12-step rule."},
        "created_at": "", "relevance": 0.9, "score": 0.9, "source": "seed",
    }
    md = _render_context_packet(
        title="leaderboard", admitted=[item], warnings=[], budget_tokens=300, include_receipt=False,
    )
    assert "Leaderboard eligibility must use the 12-step rule." in md
    assert "LeaderboardSubmissionUiState mapped" not in md
