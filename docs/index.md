---
title: Cairn
description: Persistent memory for AI coding agents
---

# Cairn — Persistent memory for AI coding agents

**Stop losing context. Stop repeating mistakes.**

Cairn gives AI coding agents a durable memory layer that survives across sessions and projects. Every decision, lesson, and preference is captured, indexed, and surfaced exactly when it matters.

## The problem

Without persistent memory, AI coding agents:

- **Lose context between sessions** — every conversation starts from zero, re-discovering architecture decisions, coding conventions, and project history.
- **Repeat the same mistakes** — debugging a tricky issue today teaches nothing to tomorrow's session. The same pitfalls get hit over and over.
- **Start from nothing in every repo** — a decision recorded in one project is invisible to the next, even on the same machine.

## The solution

Cairn is a local-first, SQLite-backed memory system that integrates with [Claude Code](https://docs.anthropic.com/en/docs/claude-code) via the Model Context Protocol (MCP). It runs entirely on your machine — no cloud required, no data leaves your device unless you opt in.

## Quick install

```bash
pip install "cairn-memory[server]"
cairn setup
```

That's it. Cairn registers itself as an MCP server, installs hooks into Claude Code, and starts capturing memories automatically.

## Key features

- **One shared store** — a single SQLite database on your machine that every agent session reads and writes, so a decision recorded in one repo is available in the next.
- **Capture** — agents store decisions, lessons, error patterns, and preferences with `cairn_store`; hooks also capture failed commands, decisions stated in prompts, and session summaries.
- **Retrieval** — vector search, BM25, time range, and tags, fused with Reciprocal Rank Fusion and reranked by a local cross-encoder.
- **Ambient surfacing** — hooks add relevant memories to the agent's context on each prompt, on a failed command, and when a file is first read or edited.
- **Task continuity** — `cairn_checkpoint` and `cairn_resume_task` save and restore task state across sessions.
- **Second opinions** — `cairn_consult_gpt`, `cairn_consult_claude`, and `cairn_review`.

The MCP server defines 15 tools and lists six of them by default. See the [MCP tools reference](reference/mcp-tools.md).

## How it compares

| Feature | Cairn | Mem0 | Zep | Copilot Memory |
|---------|-------|------|-----|----------------|
| **Local-first** | Yes — SQLite on your machine | Cloud-hosted | Cloud or self-hosted | Cloud-only |
| **Privacy** | Nothing leaves your machine | Data on their servers | Depends on deployment | Data on GitHub servers |
| **MCP native** | Yes — 15 tools, 6 listed by default | REST API | REST API | Proprietary |
| **Open source** | Yes (Apache-2.0) | Partial | Partial | No |

!!! tip "Local-first means private by default"
    Cairn stores everything in `~/.cairn/cairn.db` on your machine.

## Architecture at a glance

```
Claude Code <──MCP (stdio)──> Cairn Server
                                  │
                    ┌──────────────┼──────────────┐
                    │              │              │
              SQLite + FTS5   sqlite-vec    Local embeddings
              (memories)      (vector       (gte-modernbert-base,
                               search)       768-dim)
```

Cairn runs as a stdio MCP server spawned by Claude Code on demand. Hooks handle automatic memory capture and surfacing, and are fail-open so they never block your workflow. See the [README](https://github.com/TracqiTechnology/cairn#hooks) for the hook list.

## Next steps

<div class="grid cards" markdown>

-   :material-rocket-launch: **[Getting Started](getting-started/installation.md)**

    Install Cairn, run setup, and verify everything works in under 2 minutes.

-   :material-lightning-bolt: **[Quickstart](getting-started/quickstart.md)**

    Store your first memory, close the session, and watch it come back.

-   :material-cog: **[Configuration](getting-started/configuration.md)**

    Storage paths, environment variables, hook configuration, and MCP settings.

</div>
