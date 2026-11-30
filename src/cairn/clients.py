"""Per-client install targets: instruction files, hook configs, MCP config.

Claude Code, Codex CLI and Antigravity get the same Cairn behaviour: an
instructions block, prompt surfacing, and error surfacing. Only the files and
formats differ.

=============  ===============================  ==================================
Client         Hooks                            Instructions
=============  ===============================  ==================================
Claude Code    ~/.claude/settings.json          ~/.claude/CLAUDE.md
Codex CLI      ~/.codex/hooks.json              ~/.codex/AGENTS.md (or .override)
Antigravity    ~/.gemini/config/hooks.json      ~/.gemini/GEMINI.md
=============  ===============================  ==================================

Codex's hook format is Claude Code's; its PostToolUse also fires after a Bash
command that exits non-zero. Antigravity groups hooks by name, passes a
camelCase payload, and can inject context only from PreInvocation — the
fast_hook client adapts both directions (``--client antigravity``).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List, Tuple

CAIRN_BLOCK_RE = re.compile(r"<!-- Cairn:BEGIN[^\n]*-->.*?<!-- Cairn:END -->", re.DOTALL)

HOOK_TIMEOUT_S = 10


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def instructions_path(client: str) -> Path:
    """The global instructions file each client loads into every session."""
    if client == "codex":
        home = _codex_home()
        override = home / "AGENTS.override.md"
        # Codex uses only the first non-empty of these two files.
        try:
            if override.read_text().strip():
                return override
        except OSError:
            pass
        return home / "AGENTS.md"
    if client == "antigravity":
        return Path.home() / ".gemini" / "GEMINI.md"
    return Path.home() / ".claude" / "CLAUDE.md"


def inject_instructions(path: Path, fragment: str, *, dry_run: bool = False) -> str:
    """Insert or replace the managed Cairn block in *path*, leaving the rest
    of the file untouched. Returns what happened: created, appended,
    updated or unchanged."""
    content = path.read_text() if path.exists() else ""
    block = fragment.rstrip() + "\n"
    if CAIRN_BLOCK_RE.search(content):
        new = CAIRN_BLOCK_RE.sub(lambda _m: fragment.rstrip(), content)
        action = "unchanged" if new == content else "updated"
    else:
        sep = "" if not content or content.endswith("\n\n") else ("\n" if content.endswith("\n") else "\n\n")
        new = content + sep + block
        action = "appended" if content else "created"
    if action != "unchanged" and not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new)
    return action


def _read_json(path: Path) -> dict:
    try:
        text = path.read_text()
    except OSError:
        return {}
    if not text.strip():
        return {}
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


# (event, matcher, fast_hook hook name)
CODEX_HOOKS: List[Tuple[str, str, str]] = [
    ("UserPromptSubmit", "", "surface_prompt"),
    ("PostToolUse", "Bash", "surface_error"),
    ("PostToolUse", "apply_patch", "surface_memories"),
]


def install_codex_hooks(path: Path, python_path: str, fast_hook_path: str) -> None:
    """Merge Cairn's entries into Codex's hooks.json (Claude Code format).
    Other tools' entries are kept; a Cairn entry pointing at an old install
    is repointed."""
    data = _read_json(path)
    hooks: Dict[str, list] = data.setdefault("hooks", {})
    for event, matcher, name in CODEX_HOOKS:
        command = f"{python_path} {fast_hook_path} {name}"
        entries = hooks.setdefault(event, [])
        found = False
        for entry in entries:
            for h in entry.get("hooks", []):
                cmd = h.get("command", "")
                if "fast_hook.py" in cmd and cmd.split()[-1] == name and entry.get("matcher", "") == matcher:
                    h["command"] = command
                    h["timeout"] = HOOK_TIMEOUT_S
                    found = True
        if not found:
            entry = {"hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_S}]}
            if matcher:
                entry = {"matcher": matcher, **entry}
            entries.append(entry)
    _write_json(path, data)


def install_antigravity_hooks(path: Path, python_path: str, fast_hook_path: str) -> None:
    """Write the ``cairn`` hook group into Antigravity's hooks.json."""
    data = _read_json(path)

    def cmd(name: str) -> str:
        return f"{python_path} {fast_hook_path} {name} --client antigravity"

    data["cairn"] = {
        # PreInvocation is the only point where Antigravity accepts injected
        # context; it carries the user's prompt as lastUserInput.
        "PreInvocation": [{"type": "command", "command": cmd("surface_prompt"), "timeout": HOOK_TIMEOUT_S}],
        # PostToolUse cannot inject; a failed command's block is held by the
        # daemon and delivered with the next PreInvocation.
        "PostToolUse": [{"matcher": "run_command", "hooks": [
            {"type": "command", "command": cmd("surface_error"), "timeout": HOOK_TIMEOUT_S}]}],
    }
    _write_json(path, data)


def install_antigravity_mcp(path: Path, python_path: str) -> None:
    """Register the Cairn MCP server for Antigravity. Antigravity loads MCP
    tools lazily (behind a generic call tool) unless marked eager; the two
    tools agents use every session are eager."""
    data = _read_json(path)
    servers = data.setdefault("mcpServers", {})
    entry = servers.get("cairn")
    if not isinstance(entry, dict) or not (entry.get("command") or entry.get("serverUrl")):
        # Keep an existing entry (e.g. pointed at the shared HTTP daemon).
        entry = {"command": python_path, "args": ["-m", "cairn.server.mcp_server"]}
    tools = entry.setdefault("tools", {})
    for name in ("cairn_query", "cairn_store"):
        tools.setdefault(name, {})["eager"] = True
    servers["cairn"] = entry
    _write_json(path, data)


def antigravity_config_dir() -> Path:
    return Path.home() / ".gemini" / "config"


def codex_hooks_path() -> Path:
    return _codex_home() / "hooks.json"
