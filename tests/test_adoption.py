"""Whether surfaced memory gets used.

The query log records which memories each session was shown; the session's
transcript shows what the agent did next. A shown memory counts as used when
the agent cites or fetches its id, or edits a file the memory names.
"""
import json
import time

import pytest


def _transcript(root, session, entries):
    d = root / "-Users-k-Projects-billfold-web"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{session}.jsonl").write_text("\n".join(json.dumps(e) for e in entries))


def _tool(name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}


def _say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


@pytest.fixture
def logged(store, tmp_path):
    a = store.store(content="Never mock the session in route tests.", metadata={"event_type": "lesson_learned"},
                    skip_inference=True)
    b = store.store(content="Keep the invite code rotation in src/features/invites/api/cancel.ts.",
                    metadata={"event_type": "decision"}, skip_inference=True)
    c = store.store(content="Use pnpm, not npm.", metadata={"event_type": "user_preference"},
                    skip_inference=True)
    store.record_surfacing(query_text="route tests", session_id="s1", project="billfold-web",
                           surfaced_ids=[a, b], result_count=2, top_score=0.8)
    store.record_surfacing(query_text="install", session_id="s2", project="billfold-web",
                           surfaced_ids=[c], result_count=1, top_score=0.7)
    store.record_surfacing(query_text="x", session_id="s3", project="billfold-web",
                           surfaced_ids=[c], result_count=1, top_score=0.7)
    root = tmp_path / "projects"
    _transcript(root, "s1", [
        _say(f"Per `{a[:12]}`, the test reads the cookie directly."),
        _tool("Edit", file_path="/Users/k/Projects/billfold-web/src/features/invites/api/cancel.ts"),
    ])
    _transcript(root, "s2", [_tool("Bash", command="npm install")])
    # s3 has no transcript on this machine.
    return store, root, (a, b, c)


def test_counts_cited_and_edited_memories_as_used(logged):
    from cairn.adoption import measure
    store, root, (a, b, c) = logged
    m = measure(store._conn, transcripts_root=root, days=30)
    assert m["sessions"] == 3
    assert m["sessions_with_transcript"] == 2
    assert m["surfaced"] == 3          # memories shown in sessions with a transcript
    assert m["used"] == 2
    assert set(m["used_ids"]) == {a, b}


def test_old_sessions_are_outside_the_window(logged):
    from cairn.adoption import measure
    store, root, _ = logged
    store._conn.execute("UPDATE query_log SET ts = ?", (time.time() - 60 * 86400,))
    assert measure(store._conn, transcripts_root=root, days=30)["sessions"] == 0


def test_doctor_reports_the_rate(logged, capsys, monkeypatch):
    from cairn import cli
    store, root, _ = logged
    monkeypatch.setattr(cli, "_claude_transcripts_root", lambda: root)
    report = cli._DoctorReport(use_json=False)
    cli._doctor_check_adoption(report, store._conn)
    out = capsys.readouterr().out
    assert "2 of 3 surfaced memories were used" in out
