"""The surfacing hook blocks the agent after every edit: it gets a time budget.

Surfacing is fast once warm, but the daemon's executor is shared with stores,
maintenance and LLM-backed jobs, and the embedder reloads after idling. In
production p90 was 0.9-2.1 s and p99 3.9-4.6 s per Edit/Write. A call that
overruns its budget now answers empty at once and hands its block to the same
session's next edit, so nothing is lost and nothing waits.

Also here: one session digest per stretch of new transcript. Some clients end
and restart the underlying process constantly (one host fired SessionEnd ~50
times an hour); each must not cost an LLM call and a near-duplicate summary.
"""
import asyncio
import json
import threading
import time

import pytest

from cairn.server import hook_server as H


@pytest.fixture(autouse=True)
def _clean_state():
    H._late_surfacing.clear()
    H._digested_transcripts.clear()
    yield
    H._late_surfacing.clear()
    H._digested_transcripts.clear()


def _payload(session="sess-1"):
    return {"session_id": session, "project": "/p", "tool_input": json.dumps({"file_path": "/p/f.py"})}


def _cfg(**over):
    cfg = dict(H._DEFAULTS)
    cfg.update(over)
    return cfg


class TestSurfacingBudget:
    def test_slow_surfacing_answers_empty_within_the_budget(self, monkeypatch):
        monkeypatch.setattr(H, "_cfg", lambda: _cfg(budget_ms=80))
        release = threading.Event()

        def slow(payload):
            release.wait(2.0)
            return "[MEMORY_CONTEXT] late block"

        monkeypatch.setattr(H, "_do_surface", slow)

        async def body():
            started = time.monotonic()
            first = await H._dispatch("surface_memories", _payload())
            elapsed = time.monotonic() - started
            release.set()
            await asyncio.sleep(0.15)  # let the overrun finish in the background
            monkeypatch.setattr(H, "_do_surface", lambda payload: "[MEMORY_CONTEXT] next block")
            second = await H._dispatch("surface_memories", _payload())
            return first, elapsed, second

        first, elapsed, second = asyncio.run(body())
        assert first == {"output": "", "exit_code": 0}
        assert elapsed < 0.6, f"hook waited {elapsed:.2f}s past an 80 ms budget"
        assert "late block" in second["output"], "the overrun's block must reach the next edit"
        assert "next block" in second["output"]

    def test_reranking_leaves_time_to_answer_within_the_budget(self, monkeypatch):
        """The daemon's rerank limit is meant for queries. Surfacing has less
        time than that, and a rerank that uses it all defers every block."""
        from cairn import reranker

        monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "1500")
        monkeypatch.setattr(H, "_cfg", lambda: _cfg(budget_ms=800))
        monkeypatch.setattr(H, "_do_surface", lambda payload: str(reranker._time_limit_s()))

        out = asyncio.run(H._dispatch("surface_memories", _payload()))["output"]

        assert float(out) < 0.8

    def test_late_block_is_delivered_once_and_only_to_its_session(self, monkeypatch):
        monkeypatch.setattr(H, "_cfg", lambda: _cfg(budget_ms=50))
        release = threading.Event()
        monkeypatch.setattr(H, "_do_surface",
                            lambda payload: (release.wait(2.0), "[MEMORY_CONTEXT] late")[1])

        async def body():
            await H._dispatch("surface_memories", _payload("sess-a"))
            release.set()
            await asyncio.sleep(0.15)
            monkeypatch.setattr(H, "_do_surface", lambda payload: "")
            other = await H._dispatch("surface_memories", _payload("sess-b"))
            mine = await H._dispatch("surface_memories", _payload("sess-a"))
            again = await H._dispatch("surface_memories", _payload("sess-a"))
            return other, mine, again

        other, mine, again = asyncio.run(body())
        assert other["output"] == ""
        assert "late" in mine["output"]
        assert again["output"] == ""

    def test_fast_surfacing_is_returned_directly(self, monkeypatch):
        monkeypatch.setattr(H, "_cfg", lambda: _cfg(budget_ms=800))
        monkeypatch.setattr(H, "_do_surface", lambda payload: "[MEMORY_CONTEXT] quick")
        resp = asyncio.run(H._dispatch("surface_memories", _payload()))
        assert resp == {"output": "[MEMORY_CONTEXT] quick", "exit_code": 0}

    def test_zero_budget_disables_the_limit(self, monkeypatch):
        monkeypatch.setattr(H, "_cfg", lambda: _cfg(budget_ms=0))
        monkeypatch.setattr(H, "_do_surface", lambda payload: (time.sleep(0.2), "[MEMORY_CONTEXT] slow")[1])
        resp = asyncio.run(H._dispatch("surface_memories", _payload()))
        assert resp["output"] == "[MEMORY_CONTEXT] slow"


def _transcript(tmp_path, turns):
    path = tmp_path / "t.jsonl"
    with path.open("w") as fh:
        for i in range(turns):
            fh.write(json.dumps({"type": "user", "message": {"content": f"Question {i}: " + "why " * 60}}) + "\n")
            fh.write(json.dumps({"type": "assistant", "message": {
                "content": [{"type": "text", "text": f"Answer {i}: " + "because " * 120}]}}) + "\n")
    return path


class TestDigestOncePerNewTranscript:
    @pytest.fixture
    def capture(self, monkeypatch):
        import cairn.bridge as bridge
        import cairn.llm as llm
        calls, stored = [], []

        class _Store:
            def store(self, **kw):
                stored.append(kw)
                return "mem-000000000000"

        monkeypatch.setattr(llm, "llm_complete", lambda *a, **k: calls.append(a) or "digest text")
        monkeypatch.setattr(bridge, "_get_store", lambda: _Store())
        return calls, stored

    def test_repeated_session_end_digests_the_transcript_once(self, tmp_path, capture):
        calls, stored = capture
        payload = {"transcript_path": str(_transcript(tmp_path, 6)), "session_id": "s", "project": "/p"}
        for _ in range(5):
            H._do_compact_capture(payload, source="session-end")
        assert len(calls) == 1, "one LLM call for one stretch of transcript"
        assert len(stored) == 1

    def test_transcript_that_grew_is_digested_again(self, tmp_path, capture):
        calls, _ = capture
        path = _transcript(tmp_path, 6)
        payload = {"transcript_path": str(path), "session_id": "s", "project": "/p"}
        H._do_compact_capture(payload, source="session-end")
        _transcript(tmp_path, 30)  # same file, much more conversation
        H._do_compact_capture(payload, source="session-end")
        assert len(calls) == 2

    def test_failed_digest_is_retried(self, tmp_path, monkeypatch, capture):
        import cairn.llm as llm
        calls, stored = capture
        payload = {"transcript_path": str(_transcript(tmp_path, 6)), "session_id": "s", "project": "/p"}
        monkeypatch.setattr(llm, "llm_complete", lambda *a, **k: "")
        H._do_compact_capture(payload, source="session-end")
        assert stored == []
        monkeypatch.setattr(llm, "llm_complete", lambda *a, **k: calls.append(a) or "digest text")
        H._do_compact_capture(payload, source="session-end")
        assert len(stored) == 1
