"""fast_hook.py must hand surfaced memory to the model in a form Claude Code
actually delivers.

Claude Code adds plain hook stdout to the model's context only for
UserPromptSubmit and SessionStart. For PostToolUse and PostToolUseFailure,
plain stdout is shown in the transcript and never reaches the model; context
has to be returned as ``hookSpecificOutput.additionalContext`` JSON. Every
file-edit surfacing block Cairn ever printed was therefore invisible to the
agent (0 of 278 sessions with surfaced blocks ever cited a surfaced id).
"""
import io
import json

import pytest

from cairn.hooks import fast_hook


def _run(monkeypatch, capsys, tmp_path, hook, stdin_payload, response):
    monkeypatch.setenv("CAIRN_HOME", str(tmp_path))
    monkeypatch.setattr(fast_hook, "_is_socket_stale", lambda p: False)
    monkeypatch.setattr(fast_hook, "delegate", lambda names, payload, timeout=5.0: response)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stdin_payload)))
    monkeypatch.setattr("sys.argv", ["fast_hook.py", hook])
    code = 0
    try:
        fast_hook.main()
    except SystemExit as e:
        code = e.code or 0
    out, err = capsys.readouterr()
    return code, out, err


BLOCK = "[MEMORY_CONTEXT] Context packet for Service.kt\n- `mem-1234abcd`: retry the lease before release"


@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure", "UserPromptSubmit"])
def test_context_is_returned_as_additional_context_json(monkeypatch, capsys, tmp_path, event):
    code, out, _ = _run(
        monkeypatch, capsys, tmp_path, "surface_memories",
        {"hook_event_name": event, "session_id": "s1", "cwd": "/repo"},
        {"output": BLOCK, "exit_code": 0},
    )
    assert code == 0
    data = json.loads(out)
    assert data["hookSpecificOutput"]["hookEventName"] == event
    assert data["hookSpecificOutput"]["additionalContext"] == BLOCK


def test_empty_output_prints_nothing(monkeypatch, capsys, tmp_path):
    code, out, _ = _run(
        monkeypatch, capsys, tmp_path, "surface_memories",
        {"hook_event_name": "PostToolUse"}, {"output": "", "exit_code": 0},
    )
    assert code == 0 and out == ""


def test_blocking_guard_output_is_unchanged(monkeypatch, capsys, tmp_path):
    """A guard that blocks (exit 2) still reports on stderr, which is what
    Claude Code shows the model for a blocking PreToolUse hook."""
    code, _, err = _run(
        monkeypatch, capsys, tmp_path, "pre_push_guard",
        {"hook_event_name": "PreToolUse"}, {"output": "BLOCKED: push to main", "exit_code": 2},
    )
    assert code == 2
    assert "BLOCKED: push to main" in err


def test_unknown_event_keeps_plain_stdout(monkeypatch, capsys, tmp_path):
    """Clients that send no hook_event_name keep the old plain-text output."""
    code, out, _ = _run(
        monkeypatch, capsys, tmp_path, "surface_memories", {"session_id": "s1"},
        {"output": BLOCK, "exit_code": 0},
    )
    assert code == 0 and out.strip() == BLOCK
