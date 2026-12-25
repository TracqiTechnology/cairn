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
    assert "original" not in out


@pytest.mark.usefixtures("_reset_bridge")
def test_a_shortened_memory_names_its_original():
    from cairn.bridge import _get_store
    from cairn.server.handlers import handle_cairn_query

    nid = _get_store().store(content=LONG, metadata={"event_type": "decision", "original": "mem-0123456789ab"},
                             skip_inference=True)
    assert "the original is `mem-0123456789ab`" in _text(asyncio.run(handle_cairn_query({"ids": [nid]})))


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


@pytest.mark.parametrize("text,bad_end", [
    ("Studio iOS sim pool starvation: maxBooted=4 counts ALL booted simulators on the host. "
     "Interactive sims left booted (e.g. ds-v2-foundation, iPhone 17e obd2-gauges) count against the pool "
     "and starve CI, so release every lease and shut down private simulators before running pooled tests, "
     "including the ones Xcode boots for previews.", "(e.g."),
    ("RESOLVED: demo account receives no alerts, four stacked defects each hiding the next one, push "
     "confirmed working on the eleventh with notifications delivered for the first time ever in this project. 1. "
     "The FCM token was registered against the wrong Firebase project and every send failed silently.", " 1."),
])
def test_summary_never_ends_on_an_abbreviation_or_list_number(text, bad_end):
    s = derive_summary(text)
    assert not s.endswith(bad_end)
    assert len(s) <= MAX_SUMMARY_CHARS


def test_extract_paths_reads_repo_relative_files_off_the_text():
    from cairn.memory_format import extract_paths
    text = ("Fixed in apps/crew_core/lib/crew/watch.ex (see watch.ex ~2202); the test is "
            "apps/crew_core/test/crew/watch_test.exs. Docs: docs/contracts/tuner-v3.md. "
            "Not paths: https://github.com/a/b/pull/3, ~/.cairn/config.json, /tmp/x/y.py, e.g. 1.2.3")
    assert extract_paths(text) == ["apps/crew_core/lib/crew/watch.ex",
                                   "apps/crew_core/test/crew/watch_test.exs",
                                   "docs/contracts/tuner-v3.md"]


def test_a_durable_memory_gets_paths_from_its_text_when_none_are_given(store):
    import json
    nid = store.store(content="Keep the Gson nullable shim in src/lib/types/tune-request.ts; the server omits nulls.",
                      metadata={"event_type": "lesson_learned"}, skip_inference=True)
    meta = json.loads(store._conn.execute("SELECT metadata FROM memories WHERE node_id = ?", (nid,)).fetchone()[0])
    assert meta["paths"] == ["src/lib/types/tune-request.ts"]
    nid = store.store(content="Shipped src/lib/api/tune-requests.ts in PR 787.",
                      metadata={"event_type": "task_completion"}, skip_inference=True)
    meta = json.loads(store._conn.execute("SELECT metadata FROM memories WHERE node_id = ?", (nid,)).fetchone()[0])
    assert "paths" not in meta
