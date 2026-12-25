---
title: Configuration
description: Storage paths, environment variables, hooks, and MCP server settings
---

# Configuration

## Storage paths

Cairn stores all data locally. Here's where everything lives:

| Path | Purpose |
|------|---------|
| `~/.cairn/cairn.db` | SQLite database (memories, reminders, edges) |
| `~/.cairn/profile.json` | User profile (greeting name, timezone, role) |
| `~/.cairn/secrets.json` | Optional LLM API keys (chmod 600, never committed) |
| `~/.cairn/hooks.log` | Hook error log (for debugging hook failures) |
| `~/.cairn/backups/` | Automatic weekly backups |
| `~/.cache/cairn/` | Embedding and reranker models (`CAIRN_CACHE` moves it) |

!!! tip "Portable storage"
    Set the `CAIRN_HOME` environment variable to move the storage directory anywhere. The cache directory for models stays at `~/.cache/cairn/` regardless.

## Files modified outside `~/.cairn`

`cairn setup` modifies three files in your Claude Code configuration:

### `~/.claude.json` — MCP server registration

Adds an `cairn` entry to the `mcpServers` section:

```json
{
  "mcpServers": {
    "cairn": {
      "command": "python3",
      "args": ["-m", "cairn.server.mcp_server"],
      "env": {},
      "timeout": 3600
    }
  }
}
```

This tells Claude Code how to spawn the Cairn MCP server.

### `~/.claude/settings.json` — Hook entries

Adds the hook entries that power automatic memory capture and surfacing. See the [Hooks](#hooks) section below for details.

### `~/.claude/CLAUDE.md` — Agent instructions

Adds a managed block between `<!-- Cairn:BEGIN -->` and `<!-- Cairn:END -->` markers with instructions for using the memory tools. This block is updated on each `cairn setup` run.

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `CAIRN_HOME` | `~/.cairn` | Override the storage directory for database, profile, secrets, and logs |
| `CAIRN_IDLE_TIMEOUT` | `3600` | MCP server idle timeout in seconds. Server auto-shuts down after this period of inactivity |
| `CAIRN_CE_BUDGET_MS` | none (`1500` in the HTTP daemon) | Longest one query may spend reranking. When it runs out, that query and those of the next 30 seconds are ranked by similarity instead |
| `NO_COLOR` | (unset) | When set, disables Rich formatting in CLI output |

=== "Set temporarily"

    ```bash
    CAIRN_HOME=/path/to/storage cairn doctor
    ```

=== "Set permanently (zsh)"

    ```bash
    echo 'export CAIRN_HOME=/path/to/storage' >> ~/.zshrc
    source ~/.zshrc
    ```

## Hooks

Cairn registers these hooks for Claude Code. All hooks are **fail-open**: if a hook errors, it logs to `~/.cairn/hooks.log` and lets the operation proceed. The registration lives in `src/cairn/data/hooks-core.json`.

| Event | Hook | What it does |
|-------|------|--------------|
| `SessionStart` | `session_start` | Opens the session with a briefing of recent context |
| `UserPromptSubmit` | `auto_capture`, `surface_prompt` | Captures decisions and preferences from prompts; surfaces memories that match the prompt |
| `PostToolUse` (Edit, Write, NotebookEdit, Bash, Read) | `surface_memories` | Surfaces relevant memories; captures failed commands |
| `PostToolUseFailure` (Bash) | `surface_error` | Matches the failing command's error against error patterns and lessons |
| `PostToolUse` (ExitPlanMode) | `surface_plan` | Surfaces memories that match the approved plan |
| `PreCompact` | `pre_compact_capture` | Stores a session digest before compaction |
| `Stop` | `assistant_capture`, `session_stop`, `lessons_prompt` | Once per substantial session, asks the agent to propose edits to the repo's CLAUDE.md, docs or LESSONS.md (the `cairn-lessons` skill) |
| `SessionEnd` | `session_end` | Stores a final digest and distills the session into a reusable template |

### Disabling hooks

To disable a specific hook, remove its entry from `~/.claude/settings.json`. To disable them all, remove every Cairn entry from that file. To reinstall them later, run:

```bash
cairn setup --hooks-only
```

!!! warning "Disabling hooks reduces functionality"
    Without hooks, Cairn still works as an MCP tool server — you can manually query and store memories. But automatic capture, surfacing, and session summaries won't function.

## MCP server

Cairn runs as a **stdio MCP server** spawned by Claude Code on demand. Key characteristics:

- **Transport**: stdio (stdin/stdout JSON-RPC) by default, with no network ports. `CAIRN_TRANSPORT` selects the HTTP daemon instead.
- **Lifecycle**: Claude Code spawns the server process when it first needs an Cairn tool. The server stays alive for the duration of the session.
- **Idle timeout**: Auto-shuts down after 1 hour (3600s) of inactivity. Configurable via `CAIRN_IDLE_TIMEOUT`.
- **Memory**: each stdio session loads its own copy of the embedder, which takes 1.2–1.6 GB. The README describes running one shared HTTP daemon instead.
- **Tool count**: 15 tools, of which six are listed by default. See the [MCP tools reference](../reference/mcp-tools.md).

### Checking server status

```bash
# Verify MCP registration
cairn doctor

# Check if the server process is running
ps aux | grep cairn.server.mcp_server
```

## Auto-maintenance

Cairn runs background maintenance tasks on a schedule, tracked by marker files in `~/.cairn/`:

| Task | Cadence | Marker file | What it does |
|------|---------|-------------|--------------|
| Consolidate | 3 days | `last-consolidate` | Prunes stale low-value memories, caps session summaries |
| Compact | 3 days | `last-compact` | Merges similar memories into consolidated nodes; decisions and lessons are left alone |
| Backup | 7 days | `last-backup` | Exports full database to `~/.cairn/backups/` |
| Doctor | 7 days | `last-doctor` | Runs health checks, logs warnings |

All maintenance runs at session start and is non-blocking.

## Next steps

- **[Quickstart](quickstart.md)** — Try Cairn hands-on with your first memories.
- **[MCP Tools Reference](../reference/mcp-tools.md)** — Every registered MCP tool with its parameters.
