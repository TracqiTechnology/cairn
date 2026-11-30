"""Codex CLI and Antigravity get the same memory behaviour as Claude Code:
the instructions block, prompt surfacing, and error surfacing.

Codex: ~/.codex/hooks.json uses Claude Code's hook format; PostToolUse also
fires after a Bash command that exits non-zero (there is no
PostToolUseFailure); additionalContext JSON is accepted.

Antigravity: hooks live in named groups in ~/.gemini/config/hooks.json; the
payload is camelCase; context can only be injected from PreInvocation (as
injectSteps), so a failed command's block is held and delivered on the next
PreInvocation.
"""
import io
import json

import pytest

from cairn import clients
from cairn.hooks import fast_hook

FRAGMENT = "<!-- Cairn:BEGIN — managed by cairn setup, do not edit this block -->\n## Memory (Cairn)\nbody\n<!-- Cairn:END -->\n"


# ---------------------------------------------------------------------------
# Instructions
# ---------------------------------------------------------------------------

def test_codex_instructions_go_to_agents_md(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    assert clients.instructions_path("codex") == tmp_path / "codex" / "AGENTS.md"


def test_codex_uses_the_override_file_when_it_is_in_use(tmp_path, monkeypatch):
    """Codex reads only the first non-empty of AGENTS.override.md, AGENTS.md."""
    home = tmp_path / "codex"
    home.mkdir()
    (home / "AGENTS.override.md").write_text("# mine\n")
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert clients.instructions_path("codex") == home / "AGENTS.override.md"


def test_antigravity_instructions_go_to_gemini_md(tmp_path, monkeypatch):
    monkeypatch.setattr(clients.Path, "home", lambda: tmp_path)
    assert clients.instructions_path("antigravity") == tmp_path / ".gemini" / "GEMINI.md"


def test_inject_instructions_appends_once_and_preserves_user_text(tmp_path):
    path = tmp_path / "AGENTS.md"
    path.write_text("# My rules\nUse uv.\n")
    clients.inject_instructions(path, FRAGMENT)
    clients.inject_instructions(path, FRAGMENT)
    text = path.read_text()
    assert text.startswith("# My rules\nUse uv.\n")
    assert text.count("Cairn:BEGIN") == 1

    clients.inject_instructions(path, FRAGMENT.replace("body", "new body"))
    assert "new body" in path.read_text() and path.read_text().count("Cairn:BEGIN") == 1


# ---------------------------------------------------------------------------
# Hook installers
# ---------------------------------------------------------------------------

def test_codex_hooks_merge_into_existing_file(tmp_path):
    path = tmp_path / "hooks.json"
    other = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "other-tool", "timeout": 1}]}]}}
    path.write_text(json.dumps(other))

    clients.install_codex_hooks(path, "/py", "/h/fast_hook.py")
    clients.install_codex_hooks(path, "/py", "/h/fast_hook.py")  # idempotent
    hooks = json.loads(path.read_text())["hooks"]

    assert hooks["SessionStart"] == other["hooks"]["SessionStart"]
    prompt = [h["command"] for e in hooks["UserPromptSubmit"] for h in e["hooks"]]
    assert prompt == ["/py /h/fast_hook.py surface_prompt"]
    post = {e["matcher"]: [h["command"] for h in e["hooks"]] for e in hooks["PostToolUse"]}
    assert post == {
        "Bash": ["/py /h/fast_hook.py surface_error"],
        "apply_patch": ["/py /h/fast_hook.py surface_memories"],
    }


def test_codex_hooks_repoint_a_moved_install(tmp_path):
    path = tmp_path / "hooks.json"
    clients.install_codex_hooks(path, "/old/py", "/old/fast_hook.py")
    clients.install_codex_hooks(path, "/py", "/h/fast_hook.py")
    commands = [h["command"] for ev in json.loads(path.read_text())["hooks"].values() for e in ev for h in e["hooks"]]
    assert all(c.startswith("/py /h/fast_hook.py") for c in commands)
    assert len(commands) == 3


def test_antigravity_hooks_write_a_named_group(tmp_path):
    path = tmp_path / "hooks.json"
    path.write_text(json.dumps({"other": {"Stop": [{"type": "command", "command": "x"}]}}))
    clients.install_antigravity_hooks(path, "/py", "/h/fast_hook.py")
    data = json.loads(path.read_text())
    assert data["other"] == {"Stop": [{"type": "command", "command": "x"}]}
    group = data["cairn"]
    assert group["PreInvocation"][0]["command"] == "/py /h/fast_hook.py surface_prompt --client antigravity"
    assert group["PostToolUse"][0]["matcher"] == "run_command"
    assert group["PostToolUse"][0]["hooks"][0]["command"] == "/py /h/fast_hook.py surface_error --client antigravity"


def test_antigravity_mcp_config_tolerates_an_empty_file_and_loads_core_tools_eagerly(tmp_path):
    path = tmp_path / "mcp_config.json"
    path.write_text("")
    clients.install_antigravity_mcp(path, "/py")
    server = json.loads(path.read_text())["mcpServers"]["cairn"]
    assert server["command"] == "/py"
    assert server["args"] == ["-m", "cairn.server.mcp_server"]
    assert server["tools"] == {"cairn_query": {"eager": True}, "cairn_store": {"eager": True}}


# ---------------------------------------------------------------------------
# fast_hook client adapters
# ---------------------------------------------------------------------------

def _run_fast_hook(monkeypatch, capsys, tmp_path, argv, stdin_payload, response):
    monkeypatch.setenv("CAIRN_HOME", str(tmp_path))
    sent = {}

    def fake_delegate(names, payload, timeout=5.0):
        sent.update(payload)
        sent["_names"] = names
        return response

    monkeypatch.setattr(fast_hook, "_is_socket_stale", lambda p: False)
    monkeypatch.setattr(fast_hook, "delegate", fake_delegate)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stdin_payload)))
    monkeypatch.setattr("sys.argv", ["fast_hook.py", *argv])
    fast_hook.main()
    return sent, capsys.readouterr().out


AG_PROMPT = {
    "conversationId": "c-1",
    "workspacePaths": ["/Users/k/Projects/OBD2"],
    "lastUserInput": "why can unverified runs reach the leaderboard",
    "transcriptPath": "/t.jsonl",
}


def test_antigravity_prompt_payload_is_normalized_and_output_is_inject_steps(monkeypatch, capsys, tmp_path):
    sent, out = _run_fast_hook(
        monkeypatch, capsys, tmp_path, ["surface_prompt", "--client", "antigravity"], AG_PROMPT,
        {"output": "[MEMORY_CONTEXT] p\n- `m1` use the 12-step rule", "exit_code": 0},
    )
    assert sent["_names"] == "surface_prompt"
    assert sent["session_id"] == "c-1"
    assert sent["cwd"] == "/Users/k/Projects/OBD2"
    assert sent["prompt"] == "why can unverified runs reach the leaderboard"
    assert json.loads(out) == {"injectSteps": [{"systemMessage": {"systemMessage": "[MEMORY_CONTEXT] p\n- `m1` use the 12-step rule"}}]}


def test_antigravity_failed_command_is_deferred_and_answers_empty_json(monkeypatch, capsys, tmp_path):
    payload = {**AG_PROMPT, "toolCall": {"name": "run_command", "args": {"CommandLine": "./gradlew test"}},
               "error": "Exit code 1\nFAILURE: Build failed"}
    sent, out = _run_fast_hook(
        monkeypatch, capsys, tmp_path, ["surface_error", "--client", "antigravity"], payload,
        {"output": "", "exit_code": 0},
    )
    assert sent["tool_name"] == "Bash"
    assert sent["error"] == "Exit code 1\nFAILURE: Build failed"
    assert sent["defer"] is True
    assert json.loads(out) == {}


# ---------------------------------------------------------------------------
# Daemon: Codex shapes, deferred delivery, prompt de-duplication
# ---------------------------------------------------------------------------

from cairn.server import hook_server as H  # noqa: E402


def _patch_builder(monkeypatch, calls, md="[MEMORY_CONTEXT] x\n- `e1` known fix"):
    from cairn.server import context_handlers as ctx
    import cairn.bridge as bridge
    monkeypatch.setattr(ctx, "build_context_packet",
                        lambda db, **kw: calls.append(kw) or {"packet_markdown": md, "memories_used": ["e1"], "metrics": {}})
    monkeypatch.setattr(bridge, "_get_store", lambda: object())
    monkeypatch.setattr(H, "_cfg", lambda: dict(H._DEFAULTS, budget_ms=0))


@pytest.mark.parametrize("response,expect_query", [
    ({"output": "BUILD SUCCESSFUL", "exit_code": 0}, False),
    (json.dumps({"output": "error: cannot find symbol Foo", "exit_code": 1}), True),
    ({"stdout": "", "stderr": "fatal: not a git repository", "exitCode": 128}, True),
    ("Exit code: 2\nnpm ERR! missing script: test", True),
])
def test_codex_bash_post_tool_use_surfaces_only_failures(monkeypatch, response, expect_query):
    H._last_error_surfaced.clear()
    calls = []
    _patch_builder(monkeypatch, calls)
    block = H._do_surface_error({
        "hook_event_name": "PostToolUse", "tool_name": "Bash",
        "tool_input": json.dumps({"command": "make"}), "tool_response": response,
        "cwd": "/repo", "session_id": f"s-{len(str(response))}",
    })
    assert bool(calls) is expect_query
    assert bool(block) is expect_query


def test_codex_apply_patch_payload_yields_the_edited_file():
    patch = "*** Begin Patch\n*** Update File: src/app/Leaderboard.kt\n@@\n-a\n+b\n*** End Patch"
    for tool_input in ({"command": ["apply_patch", patch]}, {"input": patch}, json.dumps({"patch": patch})):
        assert H._file_path_from_payload({"tool_name": "apply_patch", "tool_input": tool_input}) == "src/app/Leaderboard.kt"


def test_deferred_error_block_is_delivered_with_the_next_prompt_call(monkeypatch):
    H._last_error_surfaced.clear()
    H._pending_context.clear()
    H._last_prompt.clear()
    calls = []
    _patch_builder(monkeypatch, calls)
    err = asyncio_run(H._dispatch("surface_error", {
        "tool_name": "Bash", "error": "Exit code 1\nError: Cannot find module 'express'",
        "session_id": "c-9", "cwd": "/repo", "defer": True}))
    assert err == {"output": "", "exit_code": 0}

    nxt = asyncio_run(H._dispatch("surface_prompt", {"prompt": "go on", "session_id": "c-9", "cwd": "/repo"}))
    assert "known fix" in nxt["output"]
    again = asyncio_run(H._dispatch("surface_prompt", {"prompt": "go on", "session_id": "c-9", "cwd": "/repo"}))
    assert again["output"] == ""


def test_the_same_prompt_is_not_surfaced_twice_in_a_session(monkeypatch):
    """Antigravity's PreInvocation can fire before every model call of a turn
    with the same lastUserInput."""
    H._last_prompt.clear()
    calls = []
    _patch_builder(monkeypatch, calls)
    p = {"prompt": "why do roboranch leases leak", "session_id": "c-2", "cwd": "/repo"}
    assert H._do_surface_prompt(p)
    assert H._do_surface_prompt(p) == ""
    assert len([c for c in calls if c["scope"]["project"] is not None]) == 1


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


def test_antigravity_mcp_keeps_an_existing_cairn_entry(tmp_path):
    """A user pointing Antigravity at the shared HTTP daemon keeps that; only
    the eager-tool flags are added."""
    path = tmp_path / "mcp_config.json"
    path.write_text(json.dumps({"mcpServers": {"cairn": {"serverUrl": "http://127.0.0.1:8377/mcp/"},
                                               "other": {"command": "x"}}}))
    clients.install_antigravity_mcp(path, "/py")
    servers = json.loads(path.read_text())["mcpServers"]
    assert servers["other"] == {"command": "x"}
    assert servers["cairn"]["serverUrl"] == "http://127.0.0.1:8377/mcp/"
    assert "command" not in servers["cairn"]
    assert servers["cairn"]["tools"]["cairn_query"] == {"eager": True}


def test_server_instructions_fit_codex_512_char_window():
    """Codex reads the MCP instructions field; only the first 512 characters
    are guaranteed to be kept together."""
    from cairn.server.mcp_server import _MCP_INSTRUCTIONS_CONDENSED
    assert len(_MCP_INSTRUCTIONS_CONDENSED) <= 512
    assert "cairn_query(" in _MCP_INSTRUCTIONS_CONDENSED


def _fake_home(monkeypatch, tmp_path):
    from cairn import cli
    monkeypatch.setattr(clients.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(cli, "_resolve_python_path", lambda: "/py")
    return cli


def test_setup_codex_writes_mcp_hooks_and_instructions(monkeypatch, tmp_path):
    cli = _fake_home(monkeypatch, tmp_path)
    errors = []
    cli._setup_codex(errors, tmp_path / "hooks")
    assert errors == []
    assert "[mcp_servers.cairn]" in (tmp_path / ".codex" / "config.toml").read_text()
    hooks = json.loads((tmp_path / ".codex" / "hooks.json").read_text())["hooks"]
    assert set(hooks) == {"UserPromptSubmit", "PostToolUse"}
    agents = (tmp_path / ".codex" / "AGENTS.md").read_text()
    assert "Cairn:BEGIN" in agents and "cairn_query(" in agents


def test_setup_antigravity_writes_mcp_hooks_and_instructions(monkeypatch, tmp_path):
    cli = _fake_home(monkeypatch, tmp_path)
    errors = []
    cli._setup_antigravity(errors, tmp_path / "hooks")
    assert errors == []
    cfg = tmp_path / ".gemini" / "config"
    assert json.loads((cfg / "mcp_config.json").read_text())["mcpServers"]["cairn"]["command"] == "/py"
    assert "cairn" in json.loads((cfg / "hooks.json").read_text())
    assert "Cairn:BEGIN" in (tmp_path / ".gemini" / "GEMINI.md").read_text()
