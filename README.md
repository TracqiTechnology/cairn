<h1 align="center">
  <img src="assets/cairn-banner.png" alt="Cairn: local-first memory for AI coding agents" width="100%">
</h1>

<p align="center">
  <a href="https://github.com/TracqiTechnology/cairn/actions/workflows/test.yml"><img src="https://github.com/TracqiTechnology/cairn/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <a href="https://pypi.org/project/cairn-memory/"><img src="https://img.shields.io/pypi/v/cairn-memory?color=1f9bb8" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-4d5560" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-7e8494" alt="Apache-2.0 license"></a>
</p>

Cairn is a memory store for AI coding agents. It keeps decisions, lessons, error patterns, and preferences in one SQLite database on your machine, shares them across every repo, worktree, and session, and serves them to Claude Code or any other MCP client. Embeddings and reranking run locally, and nothing leaves the machine unless you configure an LLM provider for the optional background jobs.

Retrieval benchmarks well: 0.968 Recall@5 on LongMemEval, the highest of the three systems measured under the same protocol. In about four months of our own use, the effect on agent work was mixed. See [Benchmarks](#benchmarks) and [Results in real use](#results-in-real-use).

```sh
pip install "cairn-memory[server]"
cairn setup
```

## What it does

- **One shared store.** A single SQLite database in `~/.cairn`, with sqlite-vec and FTS5. Every session on the machine reads and writes it, so a decision recorded in one repo is available in the next.
- **Capture.** Agents store memories with `cairn_store`. Session hooks also capture failed commands, decisions stated in prompts, and end-of-session summaries. Restated facts are deduplicated, and near-duplicates are merged into the existing memory instead of stored again.
- **Retrieval.** Each query runs over four channels (vector, BM25, time range, tags and entities), fuses them with Reciprocal Rank Fusion, and reranks with a local cross-encoder. If nothing clears the score floor, the query returns nothing.
- **Ambient surfacing.** When an agent reads or edits a file, a hook adds a short block of relevant memories to its context without a tool call.
- **Forgetting.** Memories decay on a per-type half-life that slows with use. Decisions, preferences, constraints, and error patterns never decay. Every removal is written to a log.
- **Built-in eval.** Judged probe sets, paired A/B tests on any config knob, and an MRR history that `cairn doctor` checks for regressions.

## Benchmarks

### LongMemEval

Cairn is measured with [MemPalace](https://github.com/mempalace/mempalace)'s published LongMemEval harness. `benchmarks/longmemeval_cairn.py` is a port of its raw mode. MemPalace's own headline number (96.6% Recall@5) was reproduced on the same machine first, then Cairn was swapped in as the retrieval backend under the same corpus construction, metrics, and fill rule. omega-memory 1.5.5, the project Cairn was forked from, runs under the same protocol via `benchmarks/longmemeval_omega.py`.

Full 500 questions, session granularity (about 53 sessions per question), no LLM in any query path:

<img src="assets/cairn-longmemeval.svg" alt="Grouped column chart of three systems on LongMemEval. omega-memory, MemPalace, Cairn: Recall@1 0.854, 0.806, 0.880; Recall@3 0.930, 0.926, 0.958; Recall@5 0.944, 0.966, 0.968; NDCG@10 0.900, 0.889, 0.923." width="680">

Notes on these numbers:

- **Weakest category.** Indirect preference questions, where the session that holds the answer shares almost no wording with the question. Cairn scores 0.833 there (0.867 on a store with write-time enrichment), MemPalace 0.967, and omega-memory 0.667.
- **Abstention.** Cairn returns only results above its score floor, and the harness ranks everything unreturned in corpus order. Relaxing the floor changes Recall@5 from 0.968 to 0.970, one question out of 500, with identical NDCG.
- **Reproducible.** The harness turns off every nondeterministic setting and makes no network calls. A run takes about 45 minutes on Apple Silicon, needs no API key, and produces the same numbers each time. The results JSON records the settings used.

```sh
python benchmarks/longmemeval_cairn.py <longmemeval_s_cleaned.json>
```

### Live store

LongMemEval uses synthetic conversations, so Cairn also runs a judged probe set against a snapshot of a real store. An LLM writes queries for stored memories in deliberately different wording, and every candidate result is graded 0–3 for relevance to form the answer key.

| Store | Probes | MRR@5 |
| --- | --- | --- |
| Our working store, about 2,300 memories (2.1.0) | 113 | 0.888 |
| Same store and probes, before the 2.1.0 tuning | 113 | 0.842 |

Each retrieval change in 2.1.0 was decided by a paired A/B on these probes and checked on LongMemEval. Changes that improved the benchmark but lost probes on the live store were not shipped; they are listed under "Measured, declined" in the [changelog](CHANGELOG.md).

## Results in real use

We ran Cairn as the memory for our own Claude Code agents for about four months, roughly a billion tokens of agent work. Results were mixed, and we did not see a clear improvement in the agents' work from using it.

An audit of that store (3,500 memories, 13,400 logged queries) found these problems:

| Problem | What the audit measured |
| --- | --- |
| The MCP server often wasn't running | stdio servers had a 1 GB memory limit, and the default embedder needs 1.2–1.6 GB. 76% of stdio starts in the final month exited about 15 seconds after launch. |
| Ambient surfacing used the wrong project | The hook compared the working directory against project slugs. In a replay over five repos, 0 of 16 surfaced memories came from the session's own project (15 of 20 after the fix). |
| Valid memories were hidden | Automatic supersession hid 557 memories. In a hand-judged sample, 18 of 20 superseded pairs were not contradictions. |
| False contradictions | 675 of 679 recorded contradictions involved a long memory, and none of 8 sampled were real. Each one removed a memory from surfaced context. |
| Background jobs stopped silently | LLM provider failures were logged at DEBUG. Enrichment, rollup, and digests produced nothing for a month. |
| Writes lost their scope | Batch stores wrote untyped rows scoped to the server's working directory, and caller tags could be truncated. |

On the 113-probe set, the fixed code returned the same results as the old code for 111 probes. The fixes are on `main` under [Unreleased](CHANGELOG.md#unreleased) and are not yet in a PyPI release.

Not yet measured:

- Whether the fixes change agent outcomes.
- How often agents call the tools, and whether what they store is useful when it comes back. We think agents struggled with both.

## Quick start

> **Using Claude Code or Codex?** Skip to [Agent setup](#agent-setup) and paste one prompt into a session.

You need Python 3.11 or newer. CI runs on macOS and Linux.

### 1. Install

```sh
pip install "cairn-memory[server]"
```

The PyPI package is `cairn-memory`; the import name and CLI are `cairn`. The `server` extra adds the MCP server.

<details>
<summary>Install from source (includes the unreleased audit fixes)</summary>

```sh
git clone https://github.com/TracqiTechnology/cairn.git
cd cairn
pip install -e ".[server]"
```

</details>

### 2. Set up

```sh
cairn setup --dry-run   # show what would change
cairn setup
```

With Claude Code on the `PATH`, setup registers the MCP server at user scope, adds hooks to `~/.claude/settings.json`, and adds a Cairn block to `~/.claude/CLAUDE.md`. For other clients, pass `--client cursor`, `windsurf`, `cline`, `codex`, `claude-desktop`, or `antigravity`. Codex and Antigravity also get hooks (prompt, failed-command and file-edit surfacing) and the instructions block; the others get the MCP server only.

The embedding model (`gte-modernbert-base`, about 570 MB) downloads on first use. Run `cairn setup --download-model` to fetch it and the reranker now.

### 3. Check it

```sh
cairn doctor   # models, database, MCP registration, hooks, store health
cairn status   # memory count, store size, model status
cairn cleanup  # archive capture noise, backfill summaries and file paths (--apply to change)
cairn compile  # a project's durable memories as .claude/cairn-rules.md (--write to install)
```

### 4. Run one shared daemon (macOS, optional)

Each stdio session starts its own server and loads its own copy of the embedder, which takes 1.2–1.6 GB per session. On macOS you can run one HTTP daemon under launchd instead:

```sh
cairn serve install          # launchd daemon on 127.0.0.1:8377
cairn serve migrate-config   # point ~/.claude.json at the daemon
cairn serve restore-config   # undo the config change
```

## Agent setup

Paste this prompt into Claude Code or Codex on the machine that should run Cairn, then review what it reports back:

```text
Install Cairn on this machine as persistent memory for my coding agents.

Done means `cairn doctor` passes, the cairn MCP server is registered with
Claude Code, and a memory stored from the CLI comes back from a query.

Work from the README at https://github.com/TracqiTechnology/cairn and
`cairn --help`:

1. Confirm Python is 3.11 or newer.
2. Install with `pip install "cairn-memory[server]"` (or pipx).
3. Run `cairn setup --dry-run` and show me what it will change. Then run
   `cairn setup --download-model`.
4. On macOS, ask me whether to run the shared daemon
   (`cairn serve install`, then `cairn serve migrate-config`).
5. Verify: `cairn doctor` passes; `cairn store "cairn install check"`
   followed by `cairn query install check` returns it.

Constraints: do not edit ~/.claude/settings.json or ~/.claude/CLAUDE.md
by hand; setup manages its own blocks. Ask before installing launchd
services. Finish with a short summary of what was installed, which files
changed, and the doctor output.
```

## How it works

**Writes.** A new memory passes noise filters first (system output, very short hook captures, raw JSON labeled as a decision). It is then compared with similar memories using per-type thresholds. A restatement bumps the existing memory, and a close variant has its new sentences appended to the existing memory. What remains is embedded, auto-tagged, and stored with a type-based TTL. In the background it is linked to related memories, checked for contradictions, and used to dismiss reminders it resolves.

**Reads.** A query runs over four channels: vector similarity, BM25 through FTS5, a time range when the query implies one ("last week"), and structured tags and entities. Reciprocal Rank Fusion combines the ranked lists, because BM25 scores and cosine similarities aren't on comparable scales. The fused list is reweighted by memory type, feedback, and age, and a local cross-encoder (`ms-marco-MiniLM-L-6-v2`) reranks the top 20. The reranker only takes the top slot when its score is confident.

**Forgetting.** Strength decays exponentially with a per-type half-life: session summaries fade in about two weeks, task completions in about a month, lessons over months. Access slows decay. A memory below the strength floor with no access history is superseded, and the removal is written to `forgetting_log`.

**Ambient loop.** Hooks do most of the work. Each prompt, and each failed command, is matched against the whole store with the session's project preferred; when nothing matches well the hook stays silent, and a strong best match comes with its full text. Reading or editing a file surfaces a short, score-filtered block of one-line summaries with ids; the agent fetches the full text by id. Failed commands become error patterns, decisions are captured from prompts, and each session opens with a briefing and closes with a summary.

### Memory types

`decision`, `lesson_learned`, `error_pattern`, `user_preference`, `constraint`, `task_completion`, `session_summary`, `advisor_insight`, and plain `memory`. The type sets the dedup threshold, search weight, and decay rate.

## MCP tools

The server defines 15 tools. By default it runs in condensed mode and lists six: `cairn_store`, `cairn_query`, `cairn_welcome`, `cairn_protocol`, `cairn_tools`, and `cairn_call`. The rest are reached through `cairn_call`. Set `CAIRN_CONDENSED=0` (or `cairn serve --no-condensed`) to list all 15 directly.

| Tool | Purpose |
| --- | --- |
| `cairn_store` | Store a memory with a type and metadata. Accepts a batch. |
| `cairn_query` | Search: semantic, phrase, regex, timeline, or browse. |
| `cairn_welcome` | Session-start briefing: recent context, reminders, profile. |
| `cairn_protocol` | Operating instructions for the session. |
| `cairn_checkpoint` / `cairn_resume_task` | Save and resume task state across sessions. |
| `cairn_memory` | Get, edit, delete, or supersede one memory by id. |
| `cairn_profile` | Read or update the user profile and preferences. |
| `cairn_remind` | Time-based reminders. |
| `cairn_maintain` | Health, consolidation, compaction, constraint management. |
| `cairn_stats` | Type breakdown, session stats, forgetting log, diagnostics. |
| `cairn_reflect` | Contradictions, how thinking on a topic changed, stale memories. |
| `cairn_consult_gpt` / `cairn_consult_claude` | Second opinion from another model. |
| `cairn_review` | Review a diff using stored conventions and past incidents. |

## Hooks

Installed by `cairn setup` for Claude Code:

| Event | Hook | What it does |
| --- | --- | --- |
| `SessionStart` | `session_start` | Opens the session with a briefing of recent context |
| `UserPromptSubmit` | `auto_capture`, `surface_prompt` | Captures decisions and preferences from prompts; surfaces memories that match the prompt |
| `PostToolUse` (Edit, Write, NotebookEdit, Bash, Read) | `surface_memories` | Surfaces relevant memories; captures failed commands |
| `PostToolUseFailure` (Bash) | `surface_error` | Matches the failing command's error against error patterns and lessons |
| `PostToolUse` (ExitPlanMode) | `surface_plan` | Surfaces memories that match the approved plan |
| `PreCompact` | `pre_compact_capture` | Stores a session digest before compaction |
| `Stop` | `assistant_capture`, `session_stop`, `lessons_prompt` | Once per substantial session, asks the agent to propose edits to the repo's CLAUDE.md, docs or LESSONS.md (the `cairn-lessons` skill) |
| `SessionEnd` | `session_end` | Stores a final digest and distills the session into a reusable template |

## Configuration

`~/.cairn/config.json` is optional. Data lives in `~/.cairn` unless `CAIRN_HOME` says otherwise.

```json
{
  "projects": {
    "paths":   {"~/android/Fleet": "fleet-android", "~/ios/Fleet": "fleet-ios"},
    "aliases": {"old-name": "new-name"}
  },
  "store":   {"require": ["project", "entity_id", "tags"]},
  "surface": {"limit": 3, "match_floor": 0.57, "max_block_chars": 600, "budget_ms": 800},
  "capture": {"lessons_prompt": true, "lessons_min_edits": 5},
  "compile": {"repos": {"~/src/fleet-web": "fleet-web"}, "exclude": [], "max_chars": 6000}
}
```

| Key | Meaning |
| --- | --- |
| `projects.paths` | Maps a checkout to its project slug when the directory name isn't the slug. A working directory otherwise resolves to its repository (linked worktrees roll up to the main checkout), then to the directory's lower-cased name. |
| `projects.aliases` | Folds a legacy slug into its successor. |
| `store.require` | Fields every `cairn_store` must carry. A missing field is an error the agent can correct, instead of a memory no scoped query will return. |
| `capture.*` | `lessons_prompt` asks, once per session that edited at least `lessons_min_edits` files, for proposed edits to the repo's own docs. `session_digests` (off) stores LLM digests of whole sessions. |
| `compile.*` | `repos` lists the checkouts whose `.claude/cairn-rules.md` the daily job regenerates; `exclude` holds memory ids to leave out; `max_chars` caps the file. |
| `surface.*` | Budgets for the ambient hook. `match_floor` is the minimum match (query cosine + 0.01 × cross-encoder logit) for prompt and failed-command surfacing; below it the hook injects nothing. When the best match reaches `full_text_match` (default 0.75) its full text, up to `full_text_chars` (2,500), is added once per session. `budget_ms` caps how long an edit waits; a slower result is delivered with the session's next call. |

## LLM provider (optional)

Retrieval, embeddings, and reranking are local. A few background features call a text LLM when a key is configured: episodic rollup, write-time query enrichment, trajectory distillation, and LLM-judged probe sets. LLM query expansion is opt-in (`CAIRN_QUERY_EXPANSION=1`). Nothing in the default query path calls an LLM, and with no key these features do nothing.

```sh
CAIRN_LLM_PROVIDER=gemini    GEMINI_API_KEY=...
CAIRN_LLM_PROVIDER=groq      GROQ_API_KEY=...        # or the generic CAIRN_LLM_API_KEY
CAIRN_LLM_PROVIDER=deepinfra DEEPINFRA_API_KEY=...
```

Built-in providers: `anthropic` (default), `openai`, `gemini`, `mistral`, `deepinfra`, `groq`, `together`, `fireworks`, `openrouter`, `xai`, `ollama`, and `openai_compat` with `CAIRN_LLM_BASE_URL`. Choose models with `CAIRN_LLM_MODEL_FAST` and `CAIRN_LLM_MODEL_STANDARD`. For rate-limited free tiers, set `CAIRN_LLM_MAX_RPM` below the provider's limit. Provider failures are logged at WARNING and reported by `cairn doctor`.

Probe sets can be graded by a decision model, which returns a probability per grade, so the answer key is the same on every run. Set `CAIRN_LLM_MODEL_DECISION=gemini-decision-1` (or `llm.decision_model` in `config.json`). On 60 hand-labeled pairs it matched the text judge's accuracy (0.65 vs 0.68) at about a third of the cost.

## Evaluating and tuning

```sh
cairn eval-retrieval --build-probes --sample-size 30   # build a judged probe set (frozen, reusable)
cairn eval-retrieval --probes <set.json>               # scored run, no provider needed
cairn eval-retrieval --probes <set.json> --ab CAIRN_CE_MODE=relevance|hybrid
cairn eval-retrieval --build-probes --from-query-log   # probes from real logged queries
cairn eval-retrieval --rejudge <set.json>              # re-grade a set with the configured judge
```

Evals run against a snapshot copy of the store, never the live one, because queries update access counts and access counts feed decay. Weekly `eval` and `doctor` maintenance jobs record the trend.

## Concurrency

Each session runs its own stdio server (or connects to the daemon) over one WAL-mode SQLite store. Any number of sessions across repos and worktrees can share it: writes are serialized with busy-timeout retries, and cross-session dedup keeps parallel sessions from storing the same fact twice. There is no coordination layer between agents. Run one agent per worktree and let git handle isolation.

## Development

```sh
git clone https://github.com/TracqiTechnology/cairn.git
cd cairn
pip install -e ".[server,dev]"
pytest
ruff check src/
```

On macOS, use a Python whose `sqlite3` can load extensions (uv-managed or python-build-standalone builds can). Without it, vector search falls back to a brute-force cosine scan.

## Provenance

Cairn began as a fork of [omega-memory](https://github.com/omega-memory/omega-memory) v1.5.5 (Apache-2.0). It is maintained independently and has diverged substantially. `LICENSE` and `NOTICE` are retained.

## License

[Apache-2.0](LICENSE) © TracQi Technology. Upstream attribution is in [NOTICE](NOTICE).
