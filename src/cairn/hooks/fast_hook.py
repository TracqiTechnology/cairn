#!/usr/bin/env python3
"""Cairn fast hook client — routes to daemon via UDS, falls back to direct.

This is a thin client that connects to the hook server running inside the
MCP process. It avoids importing any Cairn modules on the fast path, keeping
startup to ~50ms (Python interpreter only).

If the daemon socket is unavailable (MCP not started yet, or crashed),
falls back to running the original hook script directly.
"""
import json
import os
import socket
import sys
import time
from pathlib import Path


def _cairn_home():
    """Cairn data home, honoring CAIRN_HOME (env-inline; no cairn import)."""
    return Path(os.environ.get("CAIRN_HOME", str(Path.home() / ".cairn")))

# Windows uses TCP loopback; Unix uses domain socket
if sys.platform == "win32":
    SOCK_PATH = None
    HOOK_HOST = "127.0.0.1"
    HOOK_PORT = 19876
else:
    SOCK_PATH = str(_cairn_home() / "hook.sock")
    HOOK_HOST = None
    HOOK_PORT = None

# Map hook names to their original script modules for fallback
_FALLBACK_SCRIPTS = {
    "session_start": "session_start",
    "session_stop": "session_stop",
    "surface_memories": "surface_memories",
    "auto_capture": "auto_capture",
    "assistant_capture": "assistant_capture",
    "pre_add_guard": "pre_add_guard",
    "pre_push_guard": "pre_push_guard",
    "pre_deploy_guard": "pre_deploy_guard",
    "pre_commit_guard": "pre_commit_guard",
}
# Note: pre_irreversible_advisor is intentionally absent — it's daemon-only
# (advisory, never blocks) with no standalone fallback script.
# Note: pre_insight_surface is intentionally absent — it's daemon-only
# (hook_server/insights.py) with no standalone fallback script.

# Hooks that require longer timeouts (e.g., git network operations)
_SLOW_HOOKS = {"pre_push_guard"}

# Safety-critical hooks that MUST run even in fallback mode.
# These are pre-action guards that can block dangerous operations (exit code 2).
# All other hooks are informational and safe to skip if daemon is unavailable.
_BLOCKING_HOOKS = {
    "pre_add_guard", "pre_push_guard",
    "pre_deploy_guard", "pre_commit_guard",
}

# Best-effort hooks run in fallback mode but never block the session.
# (assistant_capture used to: it regex-matched phrases like "note that" in
# the assistant's last message and stored the sentence as a memory.)
_BEST_EFFORT_HOOKS: set = set()

# Retry settings for startup race (hook fires before MCP server opens socket)
# Kept low: retries only help during the narrow window where MCP server is
# actively starting.  A stale socket (daemon crashed/exited) is detected and
# cleaned up immediately — no retries needed for that case.
_CONNECT_RETRIES = 2
_CONNECT_RETRY_DELAY = 0.15  # seconds between retries


def _is_socket_stale(sock_path):
    """Check if a Unix domain socket is stale (no listener).

    A stale socket means the daemon that created it has exited without
    cleaning up.  We detect this via a non-blocking connect: if the OS
    immediately returns ECONNREFUSED, no process is listening.  In that
    case we remove the socket file so subsequent calls get a fast
    FileNotFoundError instead of wasting time on retries.

    Returns True if the socket was stale (and removed), False otherwise.
    """
    if sys.platform == "win32" or not sock_path:
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.setblocking(False)
        try:
            s.connect(sock_path)
        except BlockingIOError:
            # Connection in progress — daemon might be alive, not stale
            return False
        except ConnectionRefusedError:
            # No listener — stale socket
            try:
                os.unlink(sock_path)
            except OSError:
                pass
            return True
        except FileNotFoundError:
            return True  # Already gone
        except OSError:
            return False  # Unknown state, don't remove
        finally:
            s.close()
    except Exception:
        return False
    return False


def _detect_client() -> str:
    """Detect which AI coding client invoked this hook.

    Priority: explicit env var > heuristic detection > "unknown".
    The env var CAIRN_CLIENT is set by `cairn setup --client <name>`.
    """
    client = os.environ.get("CAIRN_CLIENT", "")
    if client:
        return client
    # Heuristic: check for known client config paths
    if os.path.exists(os.path.expanduser("~/.claude/settings.json")):
        return "claude-code"
    if os.path.exists(os.path.expanduser("~/.cursor/settings.json")):
        return "cursor"
    return "unknown"


def delegate(hook_names, payload, timeout=5.0):
    """Connect to daemon, send request, return parsed response.

    Accepts a single hook name (str) or multiple (list) for batching.
    Batch requests use {"hooks": [...]} and return {"results": [...]}.
    """
    if sys.platform == "win32":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((HOOK_HOST, HOOK_PORT))
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(SOCK_PATH)
    try:
        if isinstance(hook_names, list):
            request = json.dumps({"hooks": hook_names, **payload}).encode("utf-8")
        else:
            request = json.dumps({"hook": hook_names, **payload}).encode("utf-8")
        s.sendall(request)
        s.shutdown(socket.SHUT_WR)

        response = b""
        while True:
            chunk = s.recv(8192)
            if not chunk:
                break
            response += chunk
        return json.loads(response.decode("utf-8"))
    finally:
        s.close()


def _fallback(hook_name, payload):
    """Run the original hook script directly (cold path).

    Sets env vars from *payload* before calling mod.main() so that
    individual hook scripts (which read os.environ) see the values
    that Claude Code passed via stdin JSON.
    """
    hooks_dir = os.path.dirname(os.path.abspath(__file__))
    script_name = _FALLBACK_SCRIPTS.get(hook_name)
    if not script_name:
        if hook_name in _BLOCKING_HOOKS:
            print(f"Cairn: blocking hook '{hook_name}' has no fallback script — daemon-only", file=sys.stderr)
        return

    script_path = os.path.join(hooks_dir, f"{script_name}.py")
    if not os.path.exists(script_path):
        return

    # Bridge: set env vars from payload so hook scripts can read them.
    # Claude Code stdin JSON uses different field names than env vars:
    #   stdin: session_id, tool_name, tool_input (dict), tool_response, cwd
    #   env:   SESSION_ID, TOOL_NAME, TOOL_INPUT (str),  TOOL_OUTPUT,  PROJECT_DIR
    _ENV_MAP = {
        "session_id": "SESSION_ID",
        "tool_name": "TOOL_NAME",
        "tool_input": "TOOL_INPUT",
        "tool_response": "TOOL_OUTPUT",  # Claude Code calls it tool_response
        "tool_output": "TOOL_OUTPUT",    # legacy/internal name
        "cwd": "PROJECT_DIR",
        "project": "PROJECT_DIR",        # internal name used by some hooks
    }
    for payload_key, env_key in _ENV_MAP.items():
        val = payload.get(payload_key)
        if val:
            # tool_input/tool_response may be dicts from JSON parse — serialize
            if isinstance(val, (dict, list)):
                os.environ[env_key] = json.dumps(val)
            else:
                os.environ[env_key] = str(val)

    # Add hooks dir to path so the script can be imported
    if hooks_dir not in sys.path:
        sys.path.insert(0, hooks_dir)

    import importlib
    try:
        mod = importlib.import_module(script_name)
        if hasattr(mod, "main"):
            import inspect
            sig = inspect.signature(mod.main)
            if sig.parameters:
                mod.main(payload)
            else:
                mod.main()
    except Exception as e:
        print(f"Cairn hook fallback error ({hook_name}): {e}", file=sys.stderr)


def _log_timing(hook_name, elapsed_ms, mode):
    """Log hook timing to the Cairn hooks.log (honors CAIRN_HOME)."""
    try:
        from datetime import datetime
        log_path = _cairn_home() / "hooks.log"
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        timestamp = datetime.now().isoformat(timespec="seconds")
        data = f"[{timestamp}] fast_hook/{hook_name}: OK ({elapsed_ms:.0f}ms, {mode})\n"
        fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data.encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        pass


# Events whose hook output Claude Code delivers to the model only as
# hookSpecificOutput.additionalContext JSON. Plain stdout from PostToolUse and
# PostToolUseFailure is shown in the transcript and never reaches the model.
_CONTEXT_EVENTS = {"PostToolUse", "PostToolUseFailure", "UserPromptSubmit", "SessionStart"}


def _emit_context(text, payload):
    """Print informational hook output so the model actually receives it."""
    event = payload.get("hook_event_name")
    if event in _CONTEXT_EVENTS:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": event, "additionalContext": text}}))
    else:
        print(text)


# Antigravity names its shell tool run_command; the daemon's error surfacing
# keys on Bash.
_ANTIGRAVITY_SHELL_TOOLS = {"run_command"}


def _from_antigravity(payload, hook_names):
    """Map Antigravity's camelCase hook payload onto the fields the daemon
    reads. Antigravity accepts injected context only from PreInvocation, so
    tool-event blocks are marked for deferred delivery."""
    out = dict(payload)
    out["client"] = "antigravity"
    if payload.get("conversationId"):
        out["session_id"] = payload["conversationId"]
    workspaces = payload.get("workspacePaths") or []
    if workspaces:
        out["cwd"] = out["project"] = workspaces[0]
    if payload.get("lastUserInput"):
        out["prompt"] = payload["lastUserInput"]
    call = payload.get("toolCall") or {}
    if isinstance(call, dict) and call.get("name"):
        name = call["name"]
        out["tool_name"] = "Bash" if name in _ANTIGRAVITY_SHELL_TOOLS else name
        out["tool_input"] = json.dumps(call.get("args") or {})
    if any(h != "surface_prompt" for h in hook_names):
        out["defer"] = True
    return out


def _print_antigravity(result, hook_names):
    """Antigravity reads JSON on stdout: injectSteps from PreInvocation, an
    empty object from every other event."""
    text = ""
    if result:
        if "results" in result:
            text = "\n".join(r.get("output", "") for r in result["results"] if r.get("output"))
        else:
            text = result.get("output") or ""
    if text and "surface_prompt" in hook_names:
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]}))
    else:
        print("{}")


def _parse_payload():
    """Build payload from env vars + stdin JSON."""
    payload = {
        "tool_name": os.environ.get("TOOL_NAME", ""),
        "tool_input": os.environ.get("TOOL_INPUT", "{}"),
        "tool_output": os.environ.get("TOOL_OUTPUT", ""),
        "session_id": os.environ.get("SESSION_ID", ""),
        "project": os.environ.get("PROJECT_DIR", os.getcwd()),
        "client": _detect_client(),
        "caller_pid": os.getppid(),
    }

    # Claude Code sends hook data as JSON on stdin for ALL hook types.
    if not sys.stdin.isatty():
        try:
            raw = sys.stdin.read()
            if raw.strip():
                try:
                    stdin_data = json.loads(raw)
                    if isinstance(stdin_data, dict):
                        if "tool_response" in stdin_data and "tool_output" not in stdin_data:
                            stdin_data["tool_output"] = stdin_data["tool_response"]
                        if "cwd" in stdin_data and "project" not in stdin_data:
                            stdin_data["project"] = stdin_data["cwd"]
                        if isinstance(stdin_data.get("tool_input"), (dict, list)):
                            stdin_data["tool_input"] = json.dumps(stdin_data["tool_input"])
                        if isinstance(stdin_data.get("tool_output"), (dict, list)):
                            stdin_data["tool_output"] = json.dumps(stdin_data["tool_output"])
                        for key, val in stdin_data.items():
                            if val or not payload.get(key):
                                payload[key] = val
                except json.JSONDecodeError:
                    payload["stdin"] = raw
        except Exception:
            pass

    return payload


def main():
    if len(sys.argv) < 2:
        print("Usage: fast_hook.py <hook_name[+hook_name...]>", file=sys.stderr)
        sys.exit(1)

    t0 = time.monotonic()
    hook_names = sys.argv[1].split("+")
    client = ""
    if "--client" in sys.argv[2:]:
        i = sys.argv.index("--client", 2)
        client = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    payload = _parse_payload()
    if client == "antigravity":
        payload = _from_antigravity(payload, hook_names)
    is_batch = len(hook_names) > 1

    # Use longer timeout for hooks with network operations (e.g., git fetch)
    timeout = 5.0
    if _SLOW_HOOKS.intersection(hook_names):
        timeout = 20.0

    # Fast-path: if socket is stale (daemon exited without cleanup),
    # remove it immediately and skip to fallback — no retries needed.
    if SOCK_PATH and _is_socket_stale(SOCK_PATH):
        result = None
    else:
        # Try daemon connection with retries (handles startup race where
        # SessionStart hook fires before MCP server opens the socket).
        result = None
        for attempt in range(_CONNECT_RETRIES + 1):
            try:
                result = delegate(hook_names if is_batch else hook_names[0], payload, timeout=timeout)
                break
            except socket.timeout:
                break  # Daemon exists but slow — don't retry, fall through
            except FileNotFoundError:
                break  # Socket file missing — daemon not started, skip retries
            except (ConnectionRefusedError, OSError):
                if attempt < _CONNECT_RETRIES:
                    time.sleep(_CONNECT_RETRY_DELAY)

    elapsed_ms = (time.monotonic() - t0) * 1000

    if client == "antigravity":
        _print_antigravity(result, hook_names)
        _log_timing("+".join(hook_names), elapsed_ms, "daemon" if result is not None else "skipped")
        return

    if result is not None:
        # Daemon responded — process result
        if is_batch:
            outputs = []
            blocking_outputs = []
            exit_code = 0
            for r in result.get("results", []):
                if r.get("output"):
                    outputs.append(r["output"])
                    if r.get("exit_code"):
                        blocking_outputs.append(r["output"])
                if r.get("exit_code") and not exit_code:
                    exit_code = r["exit_code"]
            if outputs:
                if exit_code:
                    print("\n".join(outputs))
                else:
                    _emit_context("\n".join(outputs), payload)
            if exit_code and blocking_outputs:
                print("\n".join(blocking_outputs), file=sys.stderr)
            _log_timing("+".join(hook_names), elapsed_ms, "daemon")
            if exit_code:
                sys.exit(exit_code)
        else:
            if result.get("output"):
                if result.get("exit_code"):
                    print(result["output"])
                    print(result["output"], file=sys.stderr)
                else:
                    _emit_context(result["output"], payload)
            _log_timing(hook_names[0], elapsed_ms, "daemon")
            exit_code = result.get("exit_code")
            if exit_code:
                sys.exit(exit_code)
    else:
        # Daemon unavailable after retries.
        # Run fallback for safety-critical blocking hooks (pre_* guards)
        # and best-effort hooks (high-value captures that shouldn't be dropped).
        # Skip purely informational hooks to prevent the fallback stampede where
        # concurrent Python processes starve each other on CPU + SQLite locks.
        blocking = [h for h in hook_names if h in _BLOCKING_HOOKS]
        best_effort = [h for h in hook_names if h in _BEST_EFFORT_HOOKS]
        if blocking:
            for name in blocking:
                _fallback(name, payload)
        if best_effort:
            for name in best_effort:
                try:
                    _fallback(name, payload)
                except Exception:
                    pass  # Never block session for best-effort hooks
        if blocking or best_effort:
            elapsed_ms = (time.monotonic() - t0) * 1000
            _log_timing("+".join(hook_names), elapsed_ms, "fallback")
        else:
            _log_timing("+".join(hook_names), elapsed_ms, "skipped")


if __name__ == "__main__":
    main()
