# Changelog

All notable changes to Cairn will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

Fixes from an audit of a store that had run for four months (3,500 memories,
13,400 logged queries).

### Added
- **`cairn dream`, an LLM review of the knowledge memories.** It reads
  decisions, lessons and rulings in groups of near neighbours and lists which
  ones it would archive (records of how something was built), shorten to the
  reasons and lessons they hold, or replace by a newer one. A review opens the
  store read-only. Rulings are never archived or reworded, an answer that does
  not cover a group is dropped, and a lesson may not add a number or name its
  memory does not have. `dream.model` and `dream.reasoning_effort` in
  config.json pick the reviewer.
- **Archiving with undo.** `cairn dream --archive A.json B.json --apply`
  archives what two reviews both call a record, unless the memory changed
  since, is a ruling, or is named with `--keep`. `cairn dream --undo RUN` makes
  a run's memories active again. Nothing is deleted.
- **Shortening with undo.** `cairn dream --shorten A.json B.json --out PLAN`
  has the LLM put together, for each memory two reviews both call mixed, what
  either of them kept. A text that adds a name or number, drops one a review
  kept, or saves less than a third is refused. `--shorten PLAN --apply` stores
  the texts of that file. A memory keeps its id, date and edges, its original
  stays in the store as an archived memory, and `--undo` puts it back.
- **What to store: why, not how.** The server instructions, `cairn_store` and
  the CLAUDE.md block ask for why something was done, why it was done that way
  and the lessons learned. The repo, git history and PRs carry how.
- **File-keyed surfacing.** The first time a session reads or edits a file,
  the memories whose `metadata.paths` name it are shown first ("About
  <path>:"), by exact path rather than similarity, once per session. A path
  written relative to a sub-project matches on a path boundary. Files named
  in a Bash command (`sed -n`, `grep`, `cat`, after a `cd`) count as read, so
  agents that read through the shell get the same surfacing. A memory
  older than the file's last commit is marked "the file has changed since".
  Durable memories (decision, lesson, error pattern, constraint) get `paths`
  read off their text when none are given; `cairn cleanup` backfills them
  (304 memories on the four-month store).
- **Plan surfacing.** `PostToolUse` on `ExitPlanMode` (`surface_plan`)
  queries the store with the approved plan, the fullest statement of the work
  ahead, under the prompt hook's floor and rendering.
- **Lessons into the repo.** Once per session that edited at least five files
  (`capture.lessons_min_edits`), a Stop hook (`lessons_prompt`) asks the agent
  whether it learned anything a later session needs and can't get from the
  code or git, and if so to propose at most three edits to the repo's
  CLAUDE.md, docs or LESSONS.md for the user to approve, using the new
  `cairn-lessons` skill (installed by `cairn setup` to `~/.claude/skills`).
  Off with `{"capture": {"lessons_prompt": false}}`.
- **`cairn compile`** writes a project's best durable memories (preferences,
  constraints, gotchas, lessons, decisions; records of what shipped and
  verbatim quotes left out) to `.claude/cairn-rules.md`, one line each with
  its id, and imports it from the repo's CLAUDE.md through a managed block.
  Dry run unless `--write`. A daily job regenerates the repos listed in
  `compile.repos`; ids in `compile.exclude` are left out.
- **Adoption in `cairn doctor`.** For the last 30 days: how many surfaced
  memories the agent used, read from the query log and the sessions'
  transcripts (cited or fetched by id, or an edit to a file the memory names).
  On the four-month store: 0 of 34.
- **Cleanup rules.** `cairn cleanup` also archives `task_completion` records
  (`task-narrative`), background LLM agents' notes (`llm-agent`) and
  tool-failure counters (`auto-procedural`).

- **Memory summaries.** Every memory carries `metadata.summary`, one line of
  at most 280 characters. `cairn_store` takes `summary` (derived from the
  content when omitted) and `paths` (files the memory is about). Surfaced
  blocks, query results and browse show the summary instead of a 200-character
  cut of the body; `cairn_query(ids=[...])` returns the full text by id or id
  prefix.
- **`cairn cleanup`** (dry run unless `--apply`) archives automatic-capture
  noise — LLM consolidations, connection insights, session digests, prose
  captures — logs each to `forgetting_log` as `cleanup:<rule>`, and backfills
  summaries. On the four-month store: 48 archived, 1,617 summaries written.
- **Prompt surfacing.** A `UserPromptSubmit` hook (`surface_prompt`) queries
  the store with the user's prompt and injects up to the hook budget of
  decisions, lessons, constraints, preferences and error patterns. Prompts
  under three words and slash commands are skipped.
- **Error surfacing.** A `PostToolUseFailure` hook on Bash (`surface_error`)
  matches the failing lines of the error against error patterns and lessons.
  The same failure is surfaced once per session per 10 minutes.
- Both search the whole store with the session's project preferred: half of
  the cross-encoder's candidates are held for the project, and another
  project's memory has to be clearly the better match to rank first. A
  cross-repo contract or infra fact is stored under the project that produced
  it; project-first scoping hid it whenever this project had any note above
  the floor. When the best match reaches `surface.full_text_match` (0.75) its
  full text (up to `full_text_chars`, 2,500) follows the summaries, once per
  session: summaries rarely carry the endpoint, field or command an agent
  needs, and agents seldom fetch a memory by id.

- **Codex CLI and Antigravity.** `cairn setup --client codex|antigravity`
  now installs hooks and the instructions block as well as the MCP server.
  Codex: prompt and failed-Bash surfacing through `~/.codex/hooks.json`
  (Codex fires `PostToolUse` for failed commands; the exit code is read from
  `tool_response`), file-edit surfacing on `apply_patch`, instructions in
  `~/.codex/AGENTS.md`. Antigravity: hooks in `~/.gemini/config/hooks.json`
  (`--client antigravity` maps its camelCase payload and prints
  `injectSteps`); a failed `run_command` is held and delivered with the next
  `PreInvocation`, the only event that accepts context; instructions in
  `~/.gemini/GEMINI.md`; MCP config moved to
  `~/.gemini/config/mcp_config.json` with `cairn_query` and `cairn_store`
  loaded eagerly.

### Changed
- **The scheduled merge leaves decisions and lessons alone.** It picks
  sentences by rule and cuts the result at 1,000 characters, which loses parts
  of a ruling or its reason.
- The instructions block and the MCP server instructions no longer tell
  agents to call `cairn_welcome` and `cairn_protocol` at every session start.
  They say when to query, what to store, and how to write a summary. The
  server instructions fit Codex's 512-character window.
- The same prompt is surfaced once per session (Antigravity's
  `PreInvocation` repeats it before every model call).
- Session digests (pre-compact and session-end LLM summaries) are opt-in:
  `{"capture": {"session_digests": true}}`. 78% of stored digests were never
  retrieved.
- The Stop-hook fallback no longer stores sentences regex-matched from the
  assistant's replies ("note that…", "going with…").
- `cairn_store`'s description says what to store: what the repo, git history
  and PRs can't tell a later agent.

### Fixed
- **Enrichment asked the LLM about archived memories**, and wrote its queries
  to a memory whose text had changed while it waited.
- **An export and import made archived memories active again.** The export now
  carries each memory's status. Backfill no longer embeds archived memories.
- **Archived memories stayed visible in five places.** The session welcome,
  the timeline, context items by type, `query_by_type` and `find_similar`
  checked only for superseded rows, or for none.
- **Background jobs overwrote metadata that changed meanwhile.** Enrichment and
  the hash re-embed read a row, called a model, then wrote the whole metadata
  back. They now set or clear only their own key.
- **The HTTP daemon reranks again.** It had switched the cross-encoder off at
  startup because an earlier model needed 2 GB. With the current one, the 122
  frozen probes score MRR 0.87 with reranking and 0.67 without. A rerank
  in the daemon stops after `CAIRN_CE_BUDGET_MS` (1500); that query and those
  of the next 30 seconds are ranked by similarity, so an overloaded
  machine does not add the limit to every query. The weekly evaluation has no
  limit. ONNX threads no longer busy-wait, which halved the time of a rerank on
  a loaded machine.
- **Ranking without reranker scores uses similarity.** With the cross-encoder
  disabled, missing or out of time, results kept their fused channel order.
  They are now ordered by query cosine and prior, as in the reranked order: MRR
  0.79 on the frozen probes, up from 0.64.
- **One session's query no longer blocks the others.** Tool handlers ran on the
  daemon's event loop, so a query held up every other call, `/health` included.
  They now run in worker threads: `cairn_query` calls side by side, every other
  tool one at a time in arrival order. The embedder and the reranker load once
  however many queries arrive first.
- **Compaction keeps memories in their project.** `compact` and
  `synthesize_system_insights` merged memories across projects and stored the
  result without a project or entity, where no scoped query could find it.
  Clusters now stay within one project and entity, and the result keeps both.
- **Two processes downloading the same model could install a corrupt file.**
  Every download streamed into one shared `<file>.tmp`, and the checksum was
  taken from the bytes received rather than from the file on disk, so a second
  download truncating the temp file mid-stream went unnoticed and the damaged
  file was renamed into place. The reranker is fetched lazily on first use, so
  concurrent first runs hit this. Each download now writes its own temp file,
  hashes it from disk before the atomic rename, and removes it on every
  failure path. Temp files left by a killed download are removed on the next
  download of that file.
- **Decisions and lessons stored under a checkout path were invisible to every
  scoped query.** `cairn_store(project="/path/to/MxT")` stored the slug, then
  `auto_capture` rewrote the row (observation compression, for decisions,
  lessons, constraints, preferences, error patterns and advisor insights of 150+
  characters) through `update_node`, which copied the raw `metadata.project`
  into the `project` column. `update_node` now resolves the project like
  `store` does, so no write can leave a path in `project`. `cairn rekey-projects`
  repairs rows written before the fix: dry run unless `--apply`, one line per row
  (old -> new), idempotent; a path that names no project becomes NULL.
  `update_node` also no longer sets `project` to NULL when the metadata it is
  given has none (a row that took the working directory's project lost it on
  the next rewrite), and `cairn_checkpoint` / `cairn_resume_task` compare
  projects through `project_scope`, so a path argument matches the stored slug
  (checkpoint numbering and resume filtering).
- **`cairn_query` leaked other projects' memories.** `project` only added the
  project's name to the search text, and `entity_id` matched
  `entity_id = ? OR entity_id IS NULL`, so the memories stored without an
  entity (any project's) matched every entity-scoped query. On the live
  store, 33 of 35 results from `project="mxt", entity_id="mxt"` belonged to
  other projects. Both are now hard filters in every mode (semantic, unified,
  phrase, regex, browse, timeline): `project` (a slug, or a path reduced to its
  repository's slug; case-insensitive) matches only memories stored under that
  project, `entity_id` only memories with exactly that entity, and a memory
  without a project or entity never matches a query that names one. Each
  retrieval channel (vector, full-text, temporal, entity-match, graph
  expansion) applies them before its own candidate limit, so a project that
  holds a small share of the store still gets a full result list. The
  "Active Constraints" block follows the same filter; the "User Preferences"
  block is scoped by `entity_id` alone, because preferences are about the
  person and not a repository.
  Queries without `project` or `entity_id` are unchanged; `cairn_context_packet`
  with an `entity_id` no longer admits memories that have none.
- **Query ranking.** The top 20 fused candidates are now ordered by raw
  cosine plus 0.01 × the cross-encoder logit (`CAIRN_CE_MODE=relevance`, the
  new default; `hybrid` remains selectable), with feedback, priority, decay
  and an explicit temporal range kept as a damped tie-breaker
  (0.05 × ln of their product). The fused score's multipliers
  (type, decay, feedback, word overlap) separated relevant from irrelevant
  results at AUC 0.62, against 0.86 for the cosine and 0.83 for the
  cross-encoder. Strong keyword hits, which skipped the reranker, are
  reranked too. The cross-encoder reads the first 600 characters of each
  memory, halving its time (median ~400 ms to ~220 ms). Splitting "X and Y"
  queries into sub-queries is now opt-in (`decompose_queries=True`): with
  this ordering the whole query ranks as well as the parts.
  On the judged probe set (122 queries, unjudged results graded by the same
  judge): MRR 0.779 → 0.937, P@5 0.420 → 0.538, nDCG@5 0.583 → 0.745. On
  the July set (113 other queries): MRR 0.863 → 0.939, P@5 0.497 → 0.600.
- **Prompt and error surfacing could not stay silent.** `relevance` is
  normalized to the top result, so the hooks' 0.30 floor never rejected a weak
  best match. Results now carry `match`, the absolute score above; prompt and
  failed-command surfacing require `surface.match_floor` (default 0.57),
  keep the query's order instead of re-weighting by type, skip graph chains,
  and render best match first so the block budget cuts the weakest. Same
  probes through the prompt hook: relevant memory shown 76% → 93%, top item
  relevant 73% → 92%, irrelevant items 45 → 9, ~200–400 ms per prompt (was
  ~620 ms); 21 of 24 prompts with no stored answer now inject nothing
  (before: all 24 injected something).
- **Surfaced memory never reached the agent.** Claude Code delivers plain
  hook stdout to the model only for `UserPromptSubmit` and `SessionStart`;
  PostToolUse stdout is shown in the transcript only. Every file-edit block
  was invisible to the agent (0 of 278 sessions with surfaced blocks cited a
  surfaced id). `fast_hook.py` now returns context as
  `hookSpecificOutput.additionalContext`.
- Surfaced blocks no longer contain section headers with no entries.
- **`cairn_query` was not a direct tool in condensed mode.** Condensed mode (the
  default) exposed only `cairn_store`, `cairn_welcome`, `cairn_protocol`,
  `cairn_tools` and `cairn_call`, while the CLAUDE.md block written by
  `cairn setup` told agents to call `cairn_query()`, `cairn_profile()`,
  `cairn_reflect()`, `cairn_memory()` and `cairn_checkpoint` directly. In
  transcripts, agents stored three times as often as they queried, and two
  thirds of sessions that used Cairn never queried it. `cairn_query` is now
  exposed directly, the CLAUDE.md block routes the other tools through
  `cairn_call`, and a test checks every tool the block names against the
  condensed set.
- **The nightly link job created no edges.** `discover_connections` unpacked
  stored vectors as 384 floats (bge-small) and skipped every other size, so
  after the move to the 768-d embedder it scanned and linked nothing. It now
  uses the store's `EMBEDDING_DIM`. Rows with a NULL `event_type` no longer
  crash its cross-type pass, and the "Cross-cutting pattern" insight
  memories it wrote are opt-in (`generate_insights=True`). On the four-month
  store, a 30-day pass created 798 edges.
- **Automatic supersession hid valid memories.** Three separate paths
  superseded any same-type neighbour at cosine 0.75-0.88 with no project
  check — bars that predate gte-modernbert, on which the median decision
  already sits at 0.80 to its nearest neighbour. 557 valid memories were
  hidden; 18 of 20 hand-judged pairs were not contradictions. There is now one
  rule (`may_supersede`): same kind, entity and project, still active, cosine
  >= 0.90 (`CAIRN_SUPERSEDE_MIN_SIMILARITY`), or an explicit "CORRECTION to
  mem-…". `scripts/repair_supersessions.py` re-judges existing supersessions
  and restores the rest.
- **Ambient surfacing never showed a session its own project's memories.** The
  hook sent the working directory as the project and exact-matched it against
  the slug memories are tagged with. Projects are now one slug per repository
  everywhere (`cairn.project_scope`; worktrees roll up to their main checkout;
  schema v17 rewrites path-valued rows).
- Surfacing counts a memory as accessed only when it is rendered, and logs
  project, session and rendered ids (`query_log`, schema v18). The fast-path
  and hot-tier query shortcuts — which bypassed the status and project filters
  and fed a popularity loop — are removed.
- **A failing LLM provider was silent.** Failures are logged at WARNING and
  mirrored to `llm-health.json`; enrichment and rollup no longer advance their
  marker when a configured provider returns nothing.
- stdio servers exceeded their own 1 GB memory limit while loading the default
  embedder and exited ~15 s after start. The limit is 3 GB.
- The test suite could write to the real `~/.cairn` after any fixture popped
  `CAIRN_HOME`.
- Batch `cairn_store` wrote untyped rows scoped to the server's cwd.
- Caller tags could be truncated out of `metadata.tags` by auto-tagging;
  extracted terms now live in `metadata.auto_tags`.
- Sharing an `entity_id` no longer links weakly similar memories in the graph.
- Contradiction heuristics only judge short statements (<= 400 chars). On
  paragraph-length notes they fired on ordinary words ("not", "now",
  "before"/"after"): 675 of 679 recorded contradictions involved a long memory,
  none of 8 sampled were real, and each dropped a memory from surfaced packets.

### Added
- Decision-model judge for probe sets (`CAIRN_LLM_MODEL_DECISION` or
  `config.json` `llm.decision_model`; Gemini's `gemini-decision-1` is
  supported). A decision model returns a probability per grade, so the answer
  key is deterministic and carries a confidence per pair. Probe sets record
  which judge wrote them, and `cairn eval-retrieval --rejudge <set.json>`
  re-grades an existing set's questions with the configured judge.
- `scripts/llm_provider_bench.py`: `--decision-model`, and accuracy is now
  over all gold pairs (an unanswered pair is a wrong answer).
- Weekly `eval` and `doctor` maintenance jobs, and store-health checks
  (provider health, enrichment backlog, surfacing scope, supersession rate)
  shared with `cairn doctor`.
- `surface.budget_ms` (800): an edit never waits longer for surfacing; an
  overrun's block is delivered with the session's next call.
- `CAIRN_LLM_MAX_RPM`: client-side pacing for rate-limited (free-tier) keys.
- `config.json`: `projects.paths` / `projects.aliases` map checkouts and legacy
  names to slugs; `store.require` lists fields every `cairn_store` must carry.

### Changed
- Gemini defaults are `gemini-3.5-flash-lite` / `gemini-3.8-flash` (the 2.5
  models are retired for new keys).
- The HTTP daemon keeps its embedder loaded for 12 h instead of 10 min.

## [2.2.2] - 2026-12-15

### Fixed
- **`tokenizers` 1.0.0 silently disabled semantic search.** It was released on
  2026-12-15 without `Tokenizer.enable_padding`, so the embedder and the
  reranker failed to load and search fell back to hash vectors, with only a
  warning in the log. It also has no Linux x86_64 wheel, so a fresh install
  there tries to build it from source. The dependency is now `tokenizers<1`.

## [2.2.1] - 2026-07-31

### Fixed
- Vector search no longer dies silently on an extension-less SQLite.
  Embeddings now live canonically in a plain `memory_embeddings` table
  (vec0 is an index over it): when sqlite-vec cannot load, retrieval falls
  back to a brute-force cosine scan with the same contract, and a store
  moving between environments backfills in both directions at open. This
  was found when GitHub's macOS runners shipped a CPython that cannot load
  SQLite extensions and retrieval quietly degraded to text-only.

## [2.2.0] - 2026-07-31

### Added
- MCP SDK 2.0 support (the 2026-07-28 spec revision). The server detects the
  installed SDK line by capability and registers handlers accordingly: 1.x
  keeps the decorator path, 2.x uses constructor handlers with the same
  result and error semantics. The `server` extra pin relaxes back to
  `mcp>=1.0.0`.
- A test gate in the release workflow: publishing now requires a green suite
  (v2.1.1 shipped through a red main; that path is closed).

### Fixed
- CI retrieval-test flakes on slow runners: the embedding idle-unload window
  is env-configurable (`CAIRN_EMBED_IDLE_TIMEOUT_S`) and pinned high for test
  suites, and the vocabulary-bridging test now names a degraded embedding
  backend instead of failing as a retrieval regression.

## [2.1.2] - 2026-07-31

### Fixed
- Pin the `server` extra to `mcp>=1.0.0,<2`: the mcp 2.0.0 SDK (MCP spec
  2026-07-28) removed the 1.x `Server` API the daemon is built on, so fresh
  installs broke at runtime and CI has been red since it shipped. Porting to
  SDK 2.0 is tracked separately.

## [2.1.1] - 2026-07-31

### Fixed
- `cairn serve migrate-config` now migrates the user-scope registration
  (top-level `mcpServers` in `~/.claude.json`), not only per-project entries,
  and handles implied-stdio entries with no `type` key.
- The migrated URL ends in `/mcp/` so MCP clients never depend on following
  the Starlette mount's 307 redirect.

## [2.1.0] - 2026-07-25

**First release actually published to PyPI, as `cairn-memory`** — the PyPI
name `cairn` belongs to an unrelated dormant project, which also means
2.0.0's "first public release on PyPI" never happened (the tag was never
pushed and the release workflow had never run; its first run was this
release). Import name and CLI remain `cairn`; only the install command is
`pip install cairn-memory`.

Retrieval tuning cycle: every change below was decided by a paired A/B on a
frozen 113-probe live-store eval and validated on LongMemEval (full 500,
hermetic). Headline: LongMemEval R@1 0.876 → 0.880, R@5 0.958 → 0.968,
NDCG@10 0.915 → 0.923; live-store MRR 0.842 → 0.888; preference category
0.733 → 0.833 (0.867 on an enriched store).

### Added
- **doc2query write-time enrichment** (`cairn.enrichment`, daily `enrich`
  maintenance job): an LLM generates the anticipated queries a memory
  answers, phrased in different vocabulary; stored in `extracted_keywords`
  (FTS-indexed) and folded into the embedding. Vocabulary bridging happens
  once per memory on the async path — retrieval stays local and
  deterministic. Keyless installs no-op. Live-store hard-probe MRR
  0.34 → 0.55.
- **Vec-top fusion guard, default ON** (`CAIRN_VEC_TOP_GUARD=0` to disable):
  if fusion buries the vector channel's top candidate below rank 3, it is
  spliced back in at rank 3 (never above the fused top-2; abstention still
  applies). +10/-0 paired across LongMemEval-500 and the probe set
  (p ≈ 0.002). Experiment knobs `CAIRN_VEC_GUARD_DEPTH` and
  `CAIRN_TEXT_TOP_GUARD` exist but stay off: they add +0.10 on the
  LongMemEval preference category and lose 2 probes on the live store.
- **`CAIRN_FTS_KW_WEIGHT`**: bm25 column weight for the keywords column.
  Default 1.0 (measured: every down-weight tested lost more on hard probes
  than it saved on rank-1 collisions).

### Changed
- **LLM query expansion is now opt-in** (`CAIRN_QUERY_EXPANSION=1`; was
  default-on whenever a provider key existed). It is a synchronous cloud
  call at temperature 0.3 inside `query()`: with a key present it made
  retrieval nondeterministic (±1-3 questions per 30, run to run) and sent
  query text off-machine. Paired A/B measured its recall benefit as
  indistinguishable from noise (R@5 0.966 vs 0.958, p=0.29). The
  LongMemEval harness pins it off and records the setting in its results.
- **Schema v16**: `memories_fts` is now two columns
  (`content`, `extracted_keywords`) so anticipated-query terms carry their
  own bm25 weight; the update trigger fires on keyword changes (enrichment
  needs no manual FTS resync). Existing stores migrate automatically with a
  full FTS reindex.
- FACTUAL query-intent signals match whole words only (substring matching
  classified "the whole pipeline broke" as FACTUAL via "who", nearly
  disabling semantic retrieval for such queries).

### Removed
- Dead LLM-backed task-title summarizer (`task_utils.summarize_task_text`) —
  no callers; keeps that module free of LLM imports.

### Measured, declined
- FTS keyword-column down-weighting (worse at every weight tested).
- Deeper channel-top guards as defaults (benchmark +0.10, live store -2
  probes — benchmark wins that cost real retrieval quality don't ship).
- Stricter intent signals without bare `which`/`who`/`where` (zero probes
  changed outcome).

## [2.0.0] - 2026-07-23

Intended as the first public release on PyPI + GitHub Releases; in practice
the tag was never pushed and nothing was published (see 2.1.0). The default
embedding model changed dimension (384 → 768), which is why this is a major
version.

### Changed (breaking)
- **Default embedder is now `gte-modernbert-base` (768-dim), replacing
  `bge-small-en-v1.5` (384-dim).** Chosen in a full model sweep against
  LongMemEval + judged probes (only candidate to beat the old model on both,
  at ~11ms/embed). Existing 384-dim stores keep working but should upgrade:
  run `cairn setup --download-model` then **`cairn migrate-embeddings`** (backs
  up, rebuilds the vec table at the new dimension, re-embeds, verifies parity).
  Opening a store whose dimension mismatches the running model now refuses with
  instructions instead of silently corrupting retrieval.

### Added
- **Reliable, verified model provisioning.** Models download from
  version-pinned GitHub Release assets and are **sha256-verified** — a wrong or
  corrupt download fails loudly instead of installing. HuggingFace is a
  secondary mirror (still checksum-gated). The embedder **auto-downloads on
  first use** (opt out with `CAIRN_NO_MODEL_DOWNLOAD=1`).
- **Model-drift detection.** Cairn declares an intended embedder and reranker
  and warns loudly — at session start, in `cairn status`, and in `cairn doctor`
  — whenever it is running anything else, with the exact fix. `cairn doctor`
  reports the resolved model identities.
- **`cairn migrate-embeddings`** command for the dimension upgrade above.

### Fixed
- **The reranker ran silently wrong for months.** Resolution was a silent
  import-time disk-probe that fell back to `ms-marco-MiniLM-L-6-v2` while
  everything reported `bge-reranker-v2-m3`, logged only at INFO (below the
  visible threshold). The measured truth: ms-marco is as good as bge in Cairn's
  pipeline at a fraction of the cost, so it is now the **intended** default;
  bge-reranker is opt-in via `CAIRN_RERANKER_MODEL`. The silent-fallback path
  is deleted — the bug is gone by construction.
- Several CI/concurrency fixes (WAL-switch retry crash, shared-connection
  statement corruption, stale welcome cache) shipped in 1.5.3–1.5.5.

## [1.5.2] - 2026-06-11

### Fixed
- **Core/Pro boundary hardening**: Core no longer trusts local
  `cairn_platform.license.is_pro()` checks to unlock memory caps, full
  retrieval, Pro tool loading, or upgrade-message suppression. Core now uses
  plugin capabilities (`pro_tools`, `full_retrieval`, `unlimited_memory`) for
  extension-provided behavior.

## [1.5.1] - 2026-06-11

### Fixed
- **Core/Pro compatibility for Pro 1.5.x**: added compatibility imports for
  `cairn.bridge._core`, `cairn.bridge._ingest`, and `cairn.bridge._query` so
  Pro modules expecting the split bridge layout can run against public Core.
- **MCP server PID registry**: restored `cairn.server.pid_registry` for local
  lock diagnostics, orphaned stdio server cleanup, and session registration
  startup paths.

## [1.4.14] - 2026-05-19

### Fixed
- **`cairn_maintain` "Server disconnected" / RPC timeout in Claude Desktop**:
  long-running maintenance actions (`consolidate`, `compact`, `backup`,
  `restore`, `discover_connections`, `synthesize_insights`,
  `backfill_embeddings`) ran synchronous SQLite + ONNX work directly on the
  MCP server's asyncio event loop. On populated stores this blocked the stdio
  transport long enough for Claude Desktop to hit its ~4-minute RPC timeout
  and drop the connection. These actions now submit to the shared SQLite
  executor via an in-process JobRegistry and return a `job_id` in under
  500 ms; the event loop stays responsive. Poll with
  `cairn_maintain action=job_status job_id=<id>` or pass `wait=true` to keep
  the legacy blocking behavior.

## [1.3.1] - 2026-03-17

### Added
- **Condensed mode**: ~80% context token savings, enabled by default (opt out with `--no-condensed`)
- **Behavioral learning**: Pattern analysis engine that learns tool preferences, git style, session patterns, co-edit graphs, and workflow sequences
- **Advisory engine**: Context-aware suggestions for file edits, errors, deployments, and session starts
- **CrewAI integration**: Use Cairn as CrewAI's memory backend
- **Obsidian export**: `cairn export-obsidian` command for Obsidian vault export
- **Stats card**: `cairn stats --card` for shareable stats visualization
- **Framework support**: Added Codex CLI, Antigravity IDE, and venv Python resolution
- **`llms-install.md`**: Agent-autonomous installation guide
- **CLI reference**: Added `docs/cli-reference.md`
- **Code review (`cairn_review`)**: Multi-agent specialist review panel with 5 agents
  (correctness, security, performance, consistency, blast radius). Hybrid static+LLM
  analysis: 12 deterministic pattern checks (zero false positives) plus LLM for novel
  issues. Memory-powered: uses Cairn conventions, past incidents, and team preferences
  for context. Confidence gating with strict/normal/verbose modes. Fast `summarize_only`
  mode for risk assessment without LLM. Pre-commit hook at `hooks/pre_review.py`.
  Standalone engine available separately (see revue).

### Fixed
- **`_get_store()` crash** (#48): `handlers.py` imported non-existent `cairn.store` module, breaking `cairn_query(mode="browse")`, `cairn_stats`, `cairn_reflect`, and memory link/flag/supersede actions
- **Recursive `cairn_call`**: Prevented recursive calls to meta-tools
- **5 test failures** (#44): Resolved failing tests
- **Windows install docs**: Collapsed into collapsible `<details>` block

### Changed
- `cairn doctor --client` now supports `claude-desktop`, `cursor`, `windsurf`, `cline`, `codex`, `antigravity`, `venv` (was only `claude-code`)
- `export`/`import` CLI subcommands removed (use `cairn export-obsidian` for exports)

## [1.2.0] - 2026-03-04

### Added
- **Hooks in wheel**: Claude Code hooks now ship inside the pip package; `cairn hooks setup`
  auto-configures `~/.claude/settings.json` with correct paths
- **Multi-user auth**: Google Sign-In, role-based access control, self-service onboarding wizard,
  per-user data scoping across all admin API routes
- **Auth guards**: 46 API routes hardened with session verification
- **LLM provider abstraction**: Unified `llm.py` (Python) and `lib/llm.ts` (TypeScript) supporting
  Anthropic, OpenAI, and OpenAI-compatible providers via `CAIRN_LLM_PROVIDER`
- **LLM usage tracking**: Per-call cost tracking with session rollups and admin dashboard
- **Multi-model consultation**: `cairn_consult_gpt` and `cairn_consult_claude` tools for
  cross-model second opinions (replaces `cairn_lessons`)
- **Growth engine**: Thompson Sampling bandit for content optimization, attribution engine
  correlating X metrics with GitHub/PyPI, content genome pipeline
- **Scheduled jobs infrastructure**: State machine with retry logic, approval gates,
  audit trail, SLA escalation, heartbeat monitoring, Vercel cron migration
- **Query expansion**: LLM-based retrieval augmentation with strong-signal short-circuit
  and position-aware reranking (QMD-inspired)
- **System insights**: Permanent-TTL insight memories with protocol surfacing, file-triggered
  hooks, and admin graph visualization
- **Trajectory distillation**: Auto-extracts session summaries at session stop with quality gate
- **Project registry**: Unified canonical projects table with status tracking and
  auto-generation at session stop
- **Schema v13**: Unique index on forgetting_log to prevent duplicate entries
- **Coordination upgrades**: File claim gap closed with read tracking, peer-claimed commit
  blocking, auto-handoff on session stop, message priority
- **Admin dashboard**: Projects tab, LLM Usage tab, Entities tab, coordination console,
  Growth tab, Settings expansion (Profile, Agent, Memory, Projects, Integrations)
- **Website**: Next.js 16.1.6, homepage restructure, /pro page redesign, 6 new blog posts,
  HeroGraph visualization
- **Automation**: Target scanner, scan-and-reply cron, daily summary email,
  @cairn_memory multi-account infrastructure

### Changed
- sqlite_store.py split into mixin-based package (7 modules) for maintainability
- Oracle engine upgraded to thread-safe singleton
- Hook system abstracted for multi-client support (Claude Code, Cursor, Windsurf, Cline)
- Protocol adapted for multi-model providers with provider-specific notes
- Admin theme refined (violet accent, semantic signal colors)

### Fixed
- ~176 bug fixes across security, admin, knowledge, bridge, entities, growth, LLM routing
- Multi-user data isolation across 29 API routes
- Thread-safety issues in oracle and embedding engines
- Knowledge base: SSRF prevention, entity filtering, race conditions
- Bridge: full memory ID returned from dedup/evolve/reconfirm paths
- Cloud sync hardening and expanded test coverage

### Removed
- SayDo experimental module (archived)
- `cairn_lessons` tool (replaced by `cairn_consult_gpt`/`cairn_consult_claude`)

## [1.1.0] - 2026-02-25

### Added
- Automatic entity extraction from conversations (Phase 3) with async processing
  and throttle controls
- Bi-temporal data model with `valid_from`/`valid_until` for point-in-time queries
- Memory strength scoring with decay, deduplication, and `strength_min` query filter
- Memory type classification — auto-classifies on store, filterable via `memory_type`
  parameter in cairn_query
- Contradiction detection surfaced in store output
- Intelligence cards — compact [Cairn] cards for memory, decision, and learning events
  at NORMAL+ transparency
- Entity graph relationships wired into retrieval scoring
- Campaign automation v3.0 (Layers 1-3) with automation modules and proposal feed
- MCP server instructions for automatic memory usage by connected agents
- Session awareness and agent discipline protocol sections (v1.3.0)
- Admin dashboard: 3D Memory Graph visualization with bloom and clustering
- Admin dashboard: Interactive entity knowledge graph
- Admin dashboard: Skills Graph 3D visualization with manifest and API
- Admin dashboard: KnowledgeBase rewrite with folder tree, markdown preview,
  and breadcrumb navigation
- Admin dashboard: proposals feed, ambient awareness layer,
  historical coordination view
- Admin dashboard: Recharts-based Insights tab with memory sparklines and
  project charts
- Security hardening — shared validation module, coordinator handler hardening,
  write-tool rate limiting, CI dependency auditing, Dependabot
- Windows installer improvements and repair utility
- Website: downloads page, competitive positioning, OpenAI comparison blog post,
  dual-account tweet generation

### Changed
- Extracted shared `mcp_response`/`mcp_error` helpers to reduce duplication
  across server handlers
- Generate button switched from SSE to job polling for reliability
- Tweet pipeline migrated to EST with slot optimization and reply queue
- Heavy cron jobs migrated from Vercel to GitHub Actions

### Fixed
- SQLite lock contention reduced with `BEGIN IMMEDIATE` transactions and
  WAL checkpoint logic
- Connection leak in `record_metric` eliminated with hardened close/reconnect
- Stale embedding backend state causing `tuple.encode()` crash resolved
- Hook resilience improved — retry on startup race, skip informational hooks
  in fallback mode
- JIT proxy: bypass MCP SDK 1.26 `outputSchema` validation errors
- Router intent classifier no longer unconditionally overwrites session task
- Cloud sync: per-document error isolation with timeout config
- FTS5 query sanitization hardened against malformed input

## [1.0.0] - 2026-02-13

### Added
- Open-core plugin architecture (CairnPlugin base class, discover_plugins())
- Graceful degradation for all optional modules (coordination, router, entity, knowledge, profile, cloud)
- Apache-2.0 license
- GitHub Actions CI/CD (test matrix: Python 3.11, 3.12, 3.13)
- PyPI publish workflow with trusted publishers
- CONTRIBUTING.md, SECURITY.md, NOTICE
- Issue and PR templates

### Changed
- License: MIT → Apache-2.0
- Author: Tracqi Technology
- Hook server: conditional coordination handler registration
- CLI: graceful "requires cairn-pro" messages for commercial modules
- MCP server: commercial tool schemas loaded only when modules available
- Version bump: 0.6.1 → 1.0.0

## [0.6.1] - 2026-02-11

### Removed
- **Phoenix module deleted** — 1,531 lines source + 1,152 lines tests. Fully disconnected dead code: no hooks triggered it, no workflows called its 6 MCP tools, respawn requests wrote to JSON files nothing read. Session context handoff already handled by coordinator's snapshot/recover system.
- 6 MCP tools removed: `cairn_phoenix_check`, `cairn_phoenix_request`, `cairn_phoenix_complete`, `cairn_phoenix_requests`, `cairn_phoenix_handoff`, `cairn_phoenix_metrics`
- `[phoenix]` optional dependency group from pyproject.toml

### Changed
- MCP tool count: 60 (was 66)
- Test count: 1406 across 29 test files (was 1447 across 31)
- Renamed `_phoenix_recovery` → `_session_resume` in hook_server.py (pure coordinator logic, no Phoenix dependency)
- `[PHOENIX]` label → `[RESUME]` in coord handler output

## [0.5.0] - 2026-02-10

### Added
- Router auto-warmup on session start, auto-classify on every user prompt
- Router provider status surfaced in welcome briefing
- Groq re-added for simple_edit intent (speed mode)
- 1122+ tests across 28 test files, 0 lint errors

### Changed
- Router classifier status checked on start, hot-reload on config change

## [0.4.3] - 2026-02-10

### Changed
- **Router rewired**: xAI/Grok-4 as primary for exploration intent (research/AI trends), Google/Gemini as fallbacks, Groq re-added for simple_edit (speed mode)
- **Router secrets**: API keys loaded from `~/.cairn/secrets.json` — 5/5 providers active (Anthropic, OpenAI, Google, xAI, Groq)
- CI matrix: dropped Python 3.10 (unsupported), added 3.13
- Removed phantom `litellm` dependency from router extras (was never imported)
- Fixed commitizen `changelog_start_rev` to existing tag `v0.3.0`

### Fixed
- 105 ruff lint errors across src/ and tests/ (unused imports, f-strings without placeholders)
- `pre_push_guard` test subprocess import path
- `auto_claim_branch` path validation
- Feedback score inflation: clamped to valid range
- Unbounded state growth in coordination audit log
- Stale Haiku model ID updated in router defaults
- Deprecated `datetime.utcnow()` replaced with timezone-aware alternative
- Missing thread lock in coordination cleanup path

### Added
- 31 new tests: migration, reingest, reembed, lessons, classifier, concurrency coverage gaps
- Updated SCORECARD.md to v0.4.3 with post-cleanup metrics (242 memories, 4/5 providers)
- **README rewrite for public audience**: problem statement, 60-second quickstart, comparison table (vs Mem0/Zep/Copilot Memory), collapsible advanced details, contributing section, PyPI badge
- README: corrected test count (1074→1102), tool counts (22 memory + 25 coord), hooks (11)
- CONTRIBUTING.md: updated test count (1074→1102)
- SECURITY.md: added 0.3.x and 0.4.x to supported versions

### Removed
- 162 stale Gnosis-era memory artifacts (506→242 memories)
- Dead code paths identified in diagnostic audit

## [0.4.2] - 2026-02-10

### Added
- **Unified hook system**: all 11 hooks via `fast_hook.py` → daemon UDS dispatch
- `pre_push_guard` migrated from standalone script to daemon handler (12 handlers total)
- `_SLOW_HOOKS` set with configurable timeout in `fast_hook.py`
- 37 new batch protocol tests (daemon batch, client batch, fallback short-circuit, log format)
- 4 UAT test suites: memory (10 scenarios), router (4), cross-module (4) — 2,153 lines
- 83 new tests in `test_cli.py` and `test_graphs_coverage.py`

### Fixed
- Thread lock added to `get_node()` in sqlite_store.py (race condition on access_count)
- Null-guard on access_count arithmetic in bridge.py dedup path
- 19 bare `except: pass` replaced with specific exceptions + debug logging
- `cleanup_old_requests()` now uses `max_age_days` parameter (was ignored)
- Merged 3 separate `store.query()` calls into 1 in `auto_capture()` (saves 2 embedding generations)

### Removed
- Dead `HAS_NUMPY` variable from graphs.py
- Dead `get_model_history()` stub from router/engine.py

## [0.4.1] - 2026-02-10

### Fixed
- `cairn doctor` now loads sqlite-vec extension before checking vec index
- Circuit breaker cooldown recovery: embeddings resume after transient failures
- Orphaned vec index entries cleaned up on startup

## [0.4.0] - 2026-02-10

### Added
- **Router module** (10 MCP tools): multi-LLM intent classification and routing
  - ONNX prototype classifier (<2ms, no ML deps beyond existing bge-small)
  - 5 intents: coding, creative, logic, exploration, simple_edit
  - 5 providers: Anthropic, OpenAI, Google, Groq, xAI
  - 4 priority modes: cost, speed, quality, balanced
  - Context affinity tracking with switch penalties
  - Large context override (>100K tokens → Gemini)
  - `cairn_route_prompt`, `cairn_classify_intent`, `cairn_router_status`, `cairn_set_priority_mode`, `cairn_switch_model`, `cairn_get_model_config`, `cairn_get_current_model`, `cairn_router_context`, `cairn_warm_router`, `cairn_router_benchmark`
- `filter_tags` parameter for `cairn_query` with AND-logic hard filtering
- CLI `compact` and `stats` subcommands
- `scripts/migrate_magma.py` for Gnosis MAGMA → Cairn migration
- README rewrite covering all tools, architecture diagram, install flow

### Changed
- MCP tool count: 47 → 57 (+10)
- Optional module loading: `try/except ImportError` in mcp_server.py
- `pyproject.toml`: router/full optional dependency groups
- Total tests: 779

## [0.3.2] - 2026-02-10

### Added
- `filter_tags` parameter on `query_structured` (AND-logic, 3x over-fetch)
- 4 utilization gaps closed: auto-tags on store, confidence thresholds, plan capture triggers
- `pre_push_guard` enhancements: checkout target parsing, branch claim checks

### Changed
- Hooks manifest aligned with active coordination hooks
- Utilization scorecard: grade improved from C+ to A- (gap 0.3)

## [0.3.1] - 2026-02-10

### Added
- **24 coordination MCP tools re-enabled**: sessions, file/branch claims, intents, tasks, messaging, audit
- `pre_task_guard` hook: blocks edits when file's task is assigned to another agent
- Utilization scorecard tracking (SCORECARD.md)

### Changed
- **Tool optimization**: 44 → 22 MCP tools (23% → 91% utilization)
  - Phase 1: Disconnected redundant coordination schemas (44 → 25)
  - Phase 2: Merged `cairn_status` into `cairn_health`, `cairn_export`/`cairn_import` into `cairn_backup`, `cairn_cross_project_lessons` into `cairn_lessons` (25 → 22)
  - Phase 3: Activated 8 dormant tools via hook wiring (session_start: type_stats, list_preferences, auto-backup; session_stop: session_stats, timeline; surface: traverse, phrase_search)
- MCP idle timeout: 600s → 3600s (1 hour)

## [0.3.0] - 2026-02-10

### Added
- **Real multi-agent file enforcement**: PreToolUse `pre_file_guard` hook blocks Edit/Write/NotebookEdit via `sys.exit(2)` when the target file is claimed by another agent session
- **Claim TTL auto-expiry**: `CLAIM_TTL_SECONDS = 600` — file claims expire after 10 minutes of inactivity, independently of the 30-minute stale session timeout
- **Force-claim override**: `claim_file(force=True)` lets agents explicitly steal claims when coordination breaks down, with full audit trail via `log_audit(tool_name="file_claim_force")`
- `force` boolean parameter added to `cairn_file_claim` MCP tool schema
- `_clean_expired_claims()` method runs during periodic stale session cleanup
- TTL-aware `check_file()` auto-deletes expired claims on read
- Daemon parity: `handle_pre_file_guard` handler in `hook_server.py` dispatch table
- `pre_file_guard` added to `fast_hook.py` fallback scripts table
- 21 new tests in `test_pre_file_guard.py` covering blocking, self-claim, TTL expiry, force-claim, fail-open, notebook support
- Atomic write for `profile.json` via tempfile + `os.replace` to prevent corruption on crash

### Fixed
- **Deadlock in `claim_file`**: `log_audit()` was called inside `with self._lock:` — since `threading.Lock` is non-reentrant, this caused silent hangs. Audit call moved outside the lock block

### Design Decisions
- **Fail-open**: Cairn unavailability never blocks edits — coordination is opt-in safety
- **Standalone hook, not daemon-routed**: PreToolUse is on the critical path; standalone is safer if daemon crashes
- **No enforcement in single-agent mode**: Empty `SESSION_ID` skips all file guard checks

## [0.2.8] - 2026-02-10

### Added
- SECURITY.md with vulnerability reporting policy
- CHANGELOG.md in Keep-A-Changelog format (backfilled v0.2.0–v0.2.7)
- CLI memory commands: `cairn query`, `cairn store`, `cairn remember`, `cairn timeline`
- LLM-agnostic setup: `cairn setup --client claude-code` (decoupled from Claude Code)
- `cairn_task_cancel` MCP tool with handler and schema (was dead code — coordination method existed but had no MCP path)

### Changed
- Removed 6 zero-utilization MCP tools (`deduplicate`, `extract_preferences`, `constraints`, `batch_store`, `reload`, `dedup_stats`)
- Removed 3 overhead hooks (`post_edit_test`, `pre_edit_surface`, `track_file_read`), reducing per-edit Python processes from 5 to 3
- Export/import paths restricted to `~/.cairn/` (was entire home directory)
- Error messages in MCP handlers no longer leak internal details
- `~/.cairn/` directory created with mode `0o700` (owner-only access)
- Encryption key file created atomically with `O_EXCL` to prevent TOCTOU race
- Thread-safe SQLiteStore singleton via double-check locking
- Hardcoded `/opt/homebrew/bin/python3` replaced with dynamic resolution in hooks
- Silent vec-index delete failures now logged at DEBUG level
- Dedup regex compiled once at module level instead of per-query
- Hook log rotation at 5 MB cap to prevent disk fill
- `pre_push_guard` now blocks pushes on divergence via `sys.exit(2)` (was advisory-only)
- `auto_claim_file` now surfaces `[CONFLICT]` warnings instead of silently swallowing claim conflicts
- Hook timeouts increased: `coord_session_start` 3s → 10s, `coord_session_stop` 3s → 8s
- Git fetch subprocess timeout reduced from 15s to 5s to fit within hook timeouts
- Replaced deprecated `datetime.utcnow()` with `datetime.now(timezone.utc)` in hooks and coordination
- Coordination tool count: 25 handlers (was 24)

### Removed
- Dead `save()`/`load()` compatibility stubs from SQLiteStore
- Undefined `_LOAD_ATTEMPT_COUNT` global from graphs.py

### Fixed
- Numeric MCP handler parameters now clamped to safe bounds
- `.gitignore` hardened with `.env`, `*.db`, `*.log`, `*.key`, `hook.sock`, `.cairn/`
- `cancel_task` now enforces owner check — previously any session could cancel another's in-progress work
- `claim_file`/`claim_branch` catch `sqlite3.IntegrityError` for cross-process race safety
- `check_file` reads now guarded by `_lock` for consistency with write locking discipline
- `check_inbox` read + mark-as-read unified under single lock to prevent concurrent read races
- `_snapshot_session` preserves session capabilities in metadata for `_auto_reregister` recovery
- Push event logging no longer truncates commit hashes (was `[:12]`, causing hash comparison mismatches)

## [0.2.7] - 2026-02-10

### Added
- Memory visibility UX: capture confirmations, scored surfacing, health pulse, session activity summary
- Auto-feedback on surfaced memories at session stop
- Auto-compaction of lessons every 14 days at session start
- Cross-project lesson surfacing at session start
- File-extension-to-tag mapping for contextual re-ranking in edit surfacing
- `fast_hook.py` stdin bridging for fallback hook scripts
- Public SQLiteStore API: `edge_count()`, `get_last_capture_time()`, `get_session_event_counts()`
- 61 tests for hook UX output formatting

### Changed
- Disabled CoreML provider to prevent native memory leak (~700KB/op); CPU-only ONNX used instead
- Session summaries TTL reduced from LONG_TERM (2 weeks) to SHORT_TERM (1 day)
- Hooks no longer access `SQLiteStore._conn` directly (use public API)

### Fixed
- Daemon/standalone hook parity for scored surfacing, capture confirmations, and auto-feedback
- Stale surfacing file cleanup (both `.surfaced` and `.surfaced.json` files older than 24h)
- Idle watchdog task reference saved to prevent GC cancellation
- Resolved 23 test failures from broken hook imports
- Error dedup in hooks: cap at 5 errors/session, deduplicate by first-100-chars hash

## [0.2.4] - 2026-02-09

### Added
- UDS hook server for fast hook dispatch (~5ms vs ~750ms cold start)
- Graph traversal (`cairn_traverse`) with BFS over edges table, max 5 hops
- Memory compaction (`cairn_compact`) with Jaccard clustering and consolidated summaries
- Contextual re-ranking with `context_file` and `context_tags` boost
- Auto-claim file hook for implicit coordination
- Orphan process cleanup and proactive stale session GC
- 24 tests for UDS hook server, idle watchdog, and stale cleanup debounce
- UAT suite for registration, coordination, and conflict avoidance

### Fixed
- Coordination lifecycle, edge creation, and TTL gaps
- Batch embedding falls back to single-item ONNX before hash

## [0.2.3] - 2026-02-09

### Added
- bge-small-en-v1.5 as primary embedding model (384-dim, better quality than all-MiniLM-L6-v2)
- Periodic TTL garbage collection (at most once per hour via `time.monotonic()`)
- Git-aware coordination: detect uncoordinated agents via git state
- Observability: `cairn doctor`, FTS5 repair, backup, timing, plan capture

### Changed
- Python minimum version raised to 3.11+ (3.10 EOL)
- Test isolation improvements for safety

### Fixed
- bge-small-en-v1.5 HuggingFace download URLs corrected

## [0.2.2] - 2026-02-09

### Added
- Intelligence layer: constraints, cross-project lessons, smart surfacing
- Task management with deadlock detection and audit log
- Defensive hooks: read tracking and read-before-write warning
- Session recovery: snapshot/recover crashed sessions

### Fixed
- Flaky tests caused by embedding circuit-breaker leak
- Naive/aware datetime comparison bug in `query()`
- 4 documented feature gaps closed

## [0.2.1] - 2026-02-09

### Added
- `cairn_similar`: find memories similar to a given one
- `cairn_timeline`: show memories grouped by day
- `cairn_consolidate`: memory hygiene at scale (dedup, prune, optimize)
- Auto-tags: extract languages, tools, file paths, project names at store time
- Auto-relate: create `related` edges on store (similarity >= 0.45)

### Fixed
- 3 critical bugs found during UAT testing

## [0.2.0] - 2026-02-09

### Added
- SQLite + sqlite-vec backend replacing in-memory graphs + JSONL sidecar
- FTS5 full-text search for phrase queries
- Multi-agent coordination system (12 tools, 38 tests)
- Encryption at rest with `cryptography` library
- `cairn_remember`, `cairn_store`, `cairn_query`, `cairn_welcome`, `cairn_profile`
- Export/import for backup and restore
- Batch store for multiple memories in one call
- 37 handler tests covering all 21 handlers

### Changed
- Complete storage rewrite from JSONL to SQLite
- Parameterized SQL throughout (no string interpolation)

[1.0.0]: https://github.com/TracqiTechnology/cairn/compare/v0.6.1...v1.0.0
[0.6.1]: https://github.com/TracqiTechnology/cairn/compare/v0.5.0...v0.6.1
[0.5.0]: https://github.com/TracqiTechnology/cairn/compare/v0.4.3...v0.5.0
[0.4.3]: https://github.com/TracqiTechnology/cairn/compare/v0.4.1...v0.4.3
[0.4.2]: https://github.com/TracqiTechnology/cairn/compare/v0.4.1...v0.4.3
[0.4.1]: https://github.com/TracqiTechnology/cairn/compare/v0.3.0...v0.4.1
[0.4.0]: https://github.com/TracqiTechnology/cairn/compare/v0.3.0...v0.4.1
[0.3.2]: https://github.com/TracqiTechnology/cairn/compare/v0.3.0...v0.4.1
[0.3.1]: https://github.com/TracqiTechnology/cairn/compare/v0.3.0...v0.4.1
[0.3.0]: https://github.com/TracqiTechnology/cairn/compare/v0.2.8...v0.3.0
[0.2.8]: https://github.com/TracqiTechnology/cairn/compare/v0.2.7...v0.2.8
[0.2.7]: https://github.com/TracqiTechnology/cairn/compare/v0.2.2...v0.2.7
[0.2.4]: https://github.com/TracqiTechnology/cairn/compare/v0.2.2...v0.2.7
[0.2.3]: https://github.com/TracqiTechnology/cairn/compare/v0.2.2...v0.2.7
[0.2.2]: https://github.com/TracqiTechnology/cairn/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/TracqiTechnology/cairn/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/TracqiTechnology/cairn/releases/tag/v0.2.0
