# Doc map

These are the authoritative sources for this repository. The canonical agent skills read
this file before they plan, implement or review.

Much of `docs/` predates the README rewrite of 2026-07-21 and the consolidation of the MCP tool
set. Where `docs/` and the code disagree, trust the code: `src/cairn/server/registry.py` defines
the tools, and the README lists them. The Notes column flags the known cases.

| Topic | Path or command | Notes |
|---|---|---|
| Architecture overview | [../README.md](../README.md#how-it-works), [architecture.md](architecture.md) | The README is current. `architecture.md` has the search pipeline, memory lifecycle, embedding system, hook system and database schema, but its "70 tools" figure is out of date |
| Boundary and layering rules | none | `CONTRIBUTING.md#architecture` lists key modules, but names `bridge.py`, `sqlite_store.py`, `coordination.py` and `server/hook_server.py`, which are now the packages `src/cairn/bridge/`, `src/cairn/sqlite_store/` and `src/cairn/server/hook_server/` (and no coordination module exists). Use `src/cairn/` |
| ADRs | none | |
| Contracts (API, events, DB schema, shared types) | [../README.md](../README.md#mcp-tools), [../src/cairn/server/registry.py](../src/cairn/server/registry.py), [../src/cairn/schema.py](../src/cairn/schema.py), [../server.json](../server.json), [../src/cairn/data/hooks-core.json](../src/cairn/data/hooks-core.json) | The tool table (16 in code; the README says 15 and a condensed mode that lists six), the SQLite schema, the registry manifest and the hook registration. [reference/mcp-tools.md](reference/mcp-tools.md) describes about 80 tools that no longer exist; [reference/cli.md](reference/cli.md) and [reference/python-api.md](reference/python-api.md) predate the same rewrite, so check them against `cairn --help` and `src/cairn/bridge/` |
| Domain knowledge | [../README.md](../README.md), [guides/](guides/), [rrf-scoring-analysis.md](rrf-scoring-analysis.md), [memory-benchmarks-landscape-2026.md](memory-benchmarks-landscape-2026.md), [security.md](security.md), [troubleshooting.md](troubleshooting.md) | Memory types, scoring and decay, hooks, configuration. [guides/coordination.md](guides/coordination.md) and the entity and oracle guides describe tools that were removed; the README says Cairn has no coordination layer |
| Design system: overview | none | Library, CLI and MCP server with no GUI |
| Design system: tokens | none | |
| Design system: components | none | |
| Design system: usage notes | none | |
| Design handoffs and parity references | none | |
| Testing guide | [../CONTRIBUTING.md](../CONTRIBUTING.md#running-tests) | Tests are in `tests/`, 120 `test_*.py` files. `tests/conftest.py` pins a throwaway `CAIRN_HOME`, so the suite never reads or writes the real `~/.cairn` store. Needs the embedding model in `~/.cache/cairn/models/gte-modernbert-base-onnx` (CI downloads it; see `.github/workflows/test.yml`) and a Python whose `sqlite3` loads extensions (uv-managed Python does) |
| Fast loop (build or typecheck, targeted tests, lint) | `uv venv && uv pip install -e ".[dev,server]"`, then `ruff check src/ && pytest tests/test_decay.py -q` | Ran in this repo: ruff clean, 8 tests pass, 4 s. Unset `CAIRN_LLM_PROVIDER` and the LLM API keys first, as CI has none. Any one `tests/test_*.py` file works |
| Full gate | `ruff check src/ && pytest tests/ --tb=short` | CI (`.github/workflows/test.yml`) runs the same with `--cov=cairn --cov-report=term-missing`, on Python 3.11 to 3.13, on Linux and macOS. Ran in this repo on Python 3.12 without `--cov`: 2119 passed, 5 skipped, 1 deselected (`slow`), 638 s on a loaded host. The test dependency set includes `pytest-randomly`, so order is random |
| Architecture and fitness checks | none | |
| Mutation tool | none | |
| Bug-fix revert check | Revert the production change in a throwaway worktree | The new test must fail |
| Device and simulator rules | none | The tests run on the host; nothing here uses a device, simulator or emulator |
| Repo tools (Skyhook, Cairn, ...) | [../scripts/](../scripts/), [../benchmarks/](../benchmarks/), [../installer/](../installer/) | `scripts/` holds the release, store-cleanup, benchmark and model-asset scripts; `benchmarks/` the LongMemEval harness; `installer/` the macOS and Windows packaging. The `cairn` CLI (`cairn doctor`, `cairn setup`) is the operator tool |
| Consumers and producers in other repos | [../README.md](../README.md#agent-setup), [../integrations/README.md](../integrations/README.md), [../skills/cairn/SKILL.md](../skills/cairn/SKILL.md) | Every agent session uses Cairn through its MCP server and hooks. `integrations/` holds the CrewAI adapter, and `skills/cairn/` and `openclaw-skill/` are published skills for Cairn's users. `src/cairn/data/claude-md-fragment.md` is the block `cairn setup` writes into users' CLAUDE.md |
| Recipes (add a feature, endpoint, entity, ...) | none | |
