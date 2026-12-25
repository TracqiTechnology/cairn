# Doc map

These are the authoritative sources for this repository. The canonical agent skills read
this file before they plan, implement or review.

Some of `docs/` predates the README rewrite of 2026-07-21 and the consolidation of the MCP tool
set. Where `docs/` and the code disagree, trust the code: `src/cairn/server/registry.py` defines
the tools, and the README lists them. The Notes column flags the known cases.

| Topic | Path or command | Notes |
|---|---|---|
| Architecture overview | [../README.md](../README.md#how-it-works), [architecture.md](architecture.md) | The README is current. `architecture.md` covers the search pipeline, memory lifecycle, embedding system, graph, hook system and database schema, and matches the code |
| Boundary and layering rules | none | [../CONTRIBUTING.md](../CONTRIBUTING.md#architecture) lists the key modules. The one import rule written down is in the `registry.py` docstring: `registry` imports `handlers`, and `handlers` never imports `registry` at load time |
| ADRs | none | |
| Contracts (API, events, DB schema, shared types) | [../README.md](../README.md#mcp-tools), [../src/cairn/server/registry.py](../src/cairn/server/registry.py), [../src/cairn/schema.py](../src/cairn/schema.py), [../server.json](../server.json), [../src/cairn/data/hooks-core.json](../src/cairn/data/hooks-core.json) | The tool table (16 in code; the README says 15 and a condensed mode that lists six), the SQLite schema, the registry manifest and the hook registration. [reference/mcp-tools.md](reference/mcp-tools.md) is generated from the registry and lists the 15 composite tools, the 2 meta-tools, the context tools and the 23 callable-only aliases; [reference/cli.md](reference/cli.md) is read from the argument parser in `src/cairn/cli.py` (35 commands), and the signatures in [reference/python-api.md](reference/python-api.md) are read from `src/cairn/bridge/`. Regenerate them when either changes |
| Domain knowledge | [../README.md](../README.md), [guides/](guides/), [rrf-scoring-analysis.md](rrf-scoring-analysis.md), [memory-benchmarks-landscape-2026.md](memory-benchmarks-landscape-2026.md), [security.md](security.md), [troubleshooting.md](troubleshooting.md) | Memory types, scoring and decay, hooks, configuration. The guides cover only what this build has: memory, the profile and preferences, and prompt caching. Cairn has no coordination, router, knowledge-ingest, entity-registry or oracle layer. `translations/` and `docs/research/` are older copies and analyses; `.well-known/mcp/server-card.json` is a static manifest that predates the tool consolidation |
| Design system: overview | none | Library, CLI and MCP server with no GUI |
| Design system: tokens | none | |
| Design system: components | none | |
| Design system: usage notes | none | |
| Design handoffs and parity references | none | |
| Testing guide | [../CONTRIBUTING.md](../CONTRIBUTING.md#running-tests) | Tests are in `tests/`, 120 `test_*.py` files. `tests/conftest.py` pins a throwaway `CAIRN_HOME`, so the suite never reads or writes the real `~/.cairn` store. Needs the embedding model in `~/.cache/cairn/models/gte-modernbert-base-onnx` (CI downloads it; see `.github/workflows/test.yml`) and a Python whose `sqlite3` loads extensions (uv-managed Python does) |
| Fast loop (build or typecheck, targeted tests, lint) | `uv venv && uv pip install -e ".[dev,server]"`, then `ruff check src/ && pytest tests/test_decay.py -q` | Ran in this repo: ruff clean, 8 tests pass, 4 s. Unset `CAIRN_LLM_PROVIDER` and the LLM API keys first, as CI has none. Any one `tests/test_*.py` file works |
| Full gate | `ruff check src/ && pytest tests/ --tb=short` | CI (`.github/workflows/test.yml`) lints and runs the tests that reach the change (`skyhook affected`), on Python 3.11 to 3.13, on Linux and macOS, for a pull request and for the push to `main`; a run started by hand runs them all. Ran in this repo on Python 3.12 without `--cov`: 2119 passed, 5 skipped, 1 deselected (`slow`), 638 s on a loaded host. The test dependency set includes `pytest-randomly`, so order is random |
| Architecture and fitness checks | none | |
| Mutation tool | none | |
| Bug-fix revert check | Revert the production change in a throwaway worktree | The new test must fail |
| Device and simulator rules | none | The tests run on the host; nothing here uses a device, simulator or emulator |
| Repo tools (Skyhook, Cairn, ...) | [../scripts/](../scripts/), [../benchmarks/](../benchmarks/), [../installer/](../installer/) | `scripts/` holds the release, store-cleanup, benchmark and model-asset scripts; `benchmarks/` the LongMemEval harness; `installer/` the macOS and Windows packaging. The `cairn` CLI (`cairn doctor`, `cairn setup`) is the operator tool |
| Consumers and producers in other repos | [../README.md](../README.md#agent-setup), [../integrations/README.md](../integrations/README.md), [../skills/cairn/SKILL.md](../skills/cairn/SKILL.md) | Every agent session uses Cairn through its MCP server and hooks. `integrations/` holds the CrewAI adapter, and `skills/cairn/` and `openclaw-skill/` are published skills for Cairn's users. `src/cairn/data/claude-md-fragment.md` is the block `cairn setup` writes into users' CLAUDE.md |
| Recipes (add a feature, endpoint, entity, ...) | none | |
