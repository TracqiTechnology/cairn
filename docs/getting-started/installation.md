---
title: Installation
description: Install Cairn and set up persistent memory for Claude Code
---

# Installation

## Install from PyPI

=== "Core"

    ```bash
    pip install "cairn-memory[server]"
    ```

    Installs the MCP server, the hooks, and the `cairn` command. This is everything most users need.

=== "With encryption extras"

    ```bash
    pip install "cairn-memory[encrypt]"
    ```

    Adds `cryptography` and `keyring` for encryption at rest.

=== "Everything"

    ```bash
    pip install "cairn-memory[full]"
    ```

    Installs the `server` and `encrypt` extras together.

## Install from source

```bash
git clone https://github.com/TracqiTechnology/cairn.git
cd cairn
pip install -e ".[server,dev]"
cairn setup
```

The `[dev]` extra includes test dependencies (pytest, ruff, etc.) in addition to core functionality.

## Requirements

| Requirement | Details |
|-------------|---------|
| **Python** | 3.11 or higher |
| **Disk** | About 570 MB for the `gte-modernbert-base` embedding model |
| **RAM** | 1.2–1.6 GB per stdio session once the embedder loads (see the README for the shared HTTP daemon) |
| **OS** | macOS, Linux (Windows untested) |
| **Claude Code** | Required for MCP integration and hooks |

## Run setup

After installing, run the setup wizard:

```bash
cairn setup
```

This performs 5 steps:

1. **Creates `~/.cairn/`** — The storage directory for your database, profile, secrets, and logs.
2. **Prepares the embedding model** — `gte-modernbert-base` (about 570 MB) downloads on first use; `cairn setup --download-model` fetches it and the reranker now. Search runs locally with no API calls.
3. **Registers the MCP server** — Adds an `cairn` entry to `~/.claude.json` so Claude Code can spawn Cairn on demand via stdio transport.
4. **Installs hooks** — Adds the Cairn hooks to `~/.claude/settings.json` for automatic memory capture and surfacing (see the README's hook table).
5. **Updates CLAUDE.md** — Adds a managed `<!-- Cairn:BEGIN -->` block to `~/.claude/CLAUDE.md` with instructions for using the memory tools.

!!! tip "Setup is idempotent"
    You can run `cairn setup` multiple times safely. It will update existing configuration without duplicating entries.

## Verify the installation

```bash
cairn doctor
```

This checks:

- Python version and Cairn package version
- SQLite database exists and is accessible
- Embedding model is downloaded and loadable
- MCP server entry is registered in `~/.claude.json`
- Hooks are installed in `~/.claude/settings.json`
- CLAUDE.md contains the Cairn block

Example output:

```
Cairn Doctor
────────────
[OK] Python 3.12.4
[OK] Database: ~/.cairn/cairn.db (254 memories)
[OK] Embedding model: gte-modernbert-base
[OK] MCP server registered in ~/.claude.json
[OK] Hooks installed in ~/.claude/settings.json
[OK] CLAUDE.md has Cairn block

All checks passed.
```

!!! warning "If doctor reports issues"
    Run `cairn setup` again to repair missing configuration. If the embedding model download fails, check your internet connection — the model is fetched once from Hugging Face and cached locally.

## Uninstalling

To remove Cairn completely:

```bash
cairn setup --uninstall   # Removes hooks, MCP entry, and CLAUDE.md block
pip uninstall cairn-memory
rm -rf ~/.cairn            # Delete all stored memories (irreversible)
rm -rf ~/.cache/cairn      # Delete cached embedding models
```

## Next steps

- **[Quickstart](quickstart.md)** — Store your first memory and see it come back in a new session.
- **[Configuration](configuration.md)** — Customize storage paths, hooks, and environment variables.
