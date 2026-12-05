"""Capture cleanup: stop writing memories nobody reads, and archive the ones
already written.

An audit of a four-month store found the automatic writers produced records
of what was done (session digests, task completions), LLM restatements of
other memories ("[gemini-consolidation] ..."), and "Cross-cutting pattern: N
connections discovered" insights. Surfacing them cost tokens and displaced
memories that held an actual fix or rule.
"""
import json

import pytest

from cairn.hooks import fast_hook


def test_assistant_prose_capture_does_not_run_when_the_daemon_is_down():
    """The Stop-hook fallback regex-matched phrases like "note that" and
    "going with" in the assistant's last message and stored the sentence."""
    assert "assistant_capture" not in fast_hook._BEST_EFFORT_HOOKS


def _add(store, content, event_type, **meta):
    return store.store(content=content, metadata={"event_type": event_type, **meta}, skip_inference=True)


@pytest.fixture
def seeded(store):
    ids = {
        "keep_decision": _add(store, "Anonymize the lobbyists row on account deletion; eula_acceptances has no cascade.", "decision"),
        "keep_lesson": _add(store, "H2 test DBs need a random suffix or evicted Spring contexts drop shared schemas.", "lesson_learned"),
        "insight": _add(store, "Cross-cutting pattern: 6 connections discovered between lesson_learned and session_summary memories.", "advisor_insight", source="discover_connections"),
        "consolidation": _add(store, "[gemini-consolidation] The TracQi ecosystem is organized into a set of repos.", "lesson_learned", tags=["gemini-consolidation"]),
        "digest": _add(store, "Session digest: worked on the rollup test and merged PR 999.", "session_summary", tags=["session-end", "session-capture"]),
        "prose": _add(store, "Assistant decision: going with the simpler approach.", "decision", source="assistant_capture_hook"),
        # A record of what a session or pipeline did; git and the PRs hold it.
        "narrative": _add(store, "Coroner RCA completed for tqi679v4-auto (tracqi-ios #679, v4, failed at grooming).", "task_completion"),
        "agent": _add(store, "[gemini-agent:knowledge-gap-hunter] The Diagnostic Profile Screen is under development.", "lesson_learned", tags=["gemini-agent"]),
        "procedural": _add(store, "Anti-pattern: Edit failed 6 consecutive times.", "lesson_learned", source="auto_procedural"),
        # A rule that names its file: paths can be read off the text.
        "pathed": _add(store, "Never call runBlocking in TimingForegroundService; app/src/main/java/com/tracqi/TimingForegroundService.kt runs on main.", "lesson_learned"),
    }
    # A memory written before summaries existed.
    store._conn.execute(
        "UPDATE memories SET metadata = json_remove(metadata, '$.summary') WHERE node_id = ?",
        (ids["keep_lesson"],),
    )
    # One written before paths were read off the text.
    store._conn.execute(
        "UPDATE memories SET metadata = json_remove(metadata, '$.paths') WHERE node_id = ?",
        (ids["pathed"],),
    )
    store._conn.commit()
    return store, ids


def test_plan_archives_noise_and_keeps_knowledge(seeded):
    from cairn.cleanup import plan_cleanup

    store, ids = seeded
    plan = plan_cleanup(store)
    archived = {nid: reason for nid, reason in plan["archive"]}
    assert archived == {
        ids["insight"]: "connection-insight",
        ids["consolidation"]: "llm-consolidation",
        ids["digest"]: "session-digest",
        ids["prose"]: "prose-capture",
        ids["narrative"]: "task-narrative",
        ids["agent"]: "llm-agent",
        ids["procedural"]: "auto-procedural",
    }
    assert plan["summaries"] == [ids["keep_lesson"]]
    assert plan["paths"] == [(ids["pathed"], ["app/src/main/java/com/tracqi/TimingForegroundService.kt"])]


def test_plan_changes_nothing(seeded):
    from cairn.cleanup import plan_cleanup

    store, ids = seeded
    plan_cleanup(store)
    status = dict(store._conn.execute("SELECT node_id, COALESCE(status, 'active') FROM memories").fetchall())
    assert set(status.values()) == {"active"}


def test_apply_archives_logs_and_backfills_summaries(seeded):
    from cairn.cleanup import apply_cleanup, plan_cleanup

    store, ids = seeded
    counts = apply_cleanup(store, plan_cleanup(store))
    assert counts == {"connection-insight": 1, "llm-consolidation": 1, "session-digest": 1,
                      "prose-capture": 1, "task-narrative": 1, "llm-agent": 1, "auto-procedural": 1,
                      "summaries": 1, "paths": 1}

    status = dict(store._conn.execute("SELECT node_id, COALESCE(status, 'active') FROM memories").fetchall())
    assert status[ids["keep_decision"]] == "active"
    assert status[ids["keep_lesson"]] == "active"
    assert status[ids["insight"]] == "archived"

    reasons = {r[0] for r in store._conn.execute("SELECT reason FROM forgetting_log")}
    assert {"cleanup:connection-insight", "cleanup:session-digest"} <= reasons

    meta = json.loads(store._conn.execute(
        "SELECT metadata FROM memories WHERE node_id = ?", (ids["keep_lesson"],)).fetchone()[0])
    assert meta["summary"].startswith("H2 test DBs need a random suffix")
    meta = json.loads(store._conn.execute(
        "SELECT metadata FROM memories WHERE node_id = ?", (ids["pathed"],)).fetchone()[0])
    assert meta["paths"] == ["app/src/main/java/com/tracqi/TimingForegroundService.kt"]

    # Archived memories no longer come back from a query.
    hits = {r.id for r in store.query("cross-cutting connections discovered", limit=10)}
    assert ids["insight"] not in hits

    # Idempotent.
    assert apply_cleanup(store, plan_cleanup(store)) == {"summaries": 0, "paths": 0}


@pytest.mark.usefixtures("_reset_bridge")
def test_cli_cleanup_is_a_dry_run_without_apply(capsys):
    from types import SimpleNamespace

    from cairn.bridge import _get_store
    from cairn.cli import cmd_cleanup

    db = _get_store()
    _add(db, "Session digest: merged PR 1.", "session_summary")
    cmd_cleanup(SimpleNamespace(apply=False))
    assert "archive     1  session-digest" in capsys.readouterr().out
    assert db._conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'archived'").fetchone()[0] == 0

    cmd_cleanup(SimpleNamespace(apply=True))
    assert "archived     1  session-digest" in capsys.readouterr().out
    assert db._conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'archived'").fetchone()[0] == 1
