# CLI Commands

Every command is run as `cairn <command>`. The parser is in `src/cairn/cli.py`; this page is read from it, so `cairn <command> --help` shows the same arguments.

35 commands:

| Command | Purpose |
|---|---|
| [`query`](#cairn-query) | Search memories by semantic similarity or exact phrase |
| [`store`](#cairn-store) | Store a memory with a specified type |
| [`remember`](#cairn-remember) | Store a permanent user preference |
| [`timeline`](#cairn-timeline) | Show memory timeline grouped by day |
| [`setup`](#cairn-setup) | Set up Cairn: download model, initialize DB |
| [`status`](#cairn-status) | Show memory count, store size, model status |
| [`doctor`](#cairn-doctor) | Verify installation: import, model, database |
| [`migrate-home`](#cairn-migrate-home) | Migrate legacy ~/.omega data dir to ~/.cairn (non-destructive) |
| [`migrate-embeddings`](#cairn-migrate-embeddings) | Rebuild vec table + re-embed the store for the current model/dimension |
| [`migrate-db`](#cairn-migrate-db) | Migrate JSON graphs to SQLite backend |
| [`reingest`](#cairn-reingest) | Load store.jsonl entries into graph system |
| [`cleanup`](#cairn-cleanup) | Archive automatic-capture noise; backfill summaries and file paths (dry run by default) |
| [`rekey-projects`](#cairn-rekey-projects) | Re-key memories stored under a filesystem path to the project slug (dry run by default) |
| [`compile`](#cairn-compile) | Write a project's durable memories to .claude/cairn-rules.md (dry run by default) |
| [`consolidate`](#cairn-consolidate) | Deduplicate, prune, and optimize memory |
| [`rollup`](#cairn-rollup) | Synthesize aging episodic memories into durable project_history (LLM) |
| [`dream`](#cairn-dream) | Review the knowledge memories with the LLM, archive or shorten what two reviews agree on, or undo that |
| [`link`](#cairn-link) | Discover and link related memories (vector-similarity edges) |
| [`gc`](#cairn-gc) | Storage GC: re-embed hash-tainted rows, drain dead queues, VACUUM |
| [`backup`](#cairn-backup) | Back up cairn.db to ~/.cairn/backups/ (keeps last 5) |
| [`compact`](#cairn-compact) | Cluster and summarize related memories |
| [`stats`](#cairn-stats) | Show memory type distribution and health summary |
| [`activity`](#cairn-activity) | Show recent session activity overview |
| [`logs`](#cairn-logs) | Show recent hook errors from hooks.log |
| [`validate`](#cairn-validate) | Validate cairn.db integrity (SQLite + FTS5) |
| [`serve`](#cairn-serve) | Run MCP server (stdio or HTTP daemon) |
| [`proxy`](#cairn-proxy) | Manage jit-proxy daemon |
| [`hooks`](#cairn-hooks) | Manage Claude Code hooks |
| [`remind`](#cairn-remind) | Manage time-based reminders (experimental) |
| [`export-obsidian`](#cairn-export-obsidian) | Export memories as Obsidian-compatible markdown files |
| [`eval-retrieval`](#cairn-eval-retrieval) | Evaluate retrieval quality with probe queries |
| [`eval-context-packet`](#cairn-eval-context-packet) | Evaluate task-aware context packet quality |
| [`backfill-context-packet`](#cairn-backfill-context-packet) | Preview or apply context packet miss edge backfill |
| [`diagnose-context-packet`](#cairn-diagnose-context-packet) | Explain context packet misses from an eval report |
| [`maintain-context-packet`](#cairn-maintain-context-packet) | Run packet eval plus capped miss backfill. |

## Commands

### `cairn query`

Search memories by semantic similarity or exact phrase

```
cairn query [-h] [--exact] [--limit LIMIT] [--json] query_text [query_text ...]
```

| Argument | Description |
|---|---|
| `query_text` | Search text |
| `--exact` | Use FTS5 exact phrase search instead of semantic |
| `--limit` `LIMIT` | Max results (default: 10) |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn store`

Store a memory with a specified type

```
cairn store [-h] [-t {memory,lesson,decision,error,task,preference}] [--json] content [content ...]
```

| Argument | Description |
|---|---|
| `content` | Memory content |
| `-t`, `--type` | Memory type (default: memory) (one of `memory`, `lesson`, `decision`, `error`, `task`, `preference`) |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn remember`

Store a permanent user preference

```
cairn remember [-h] [--json] text [text ...]
```

| Argument | Description |
|---|---|
| `text` | Preference text |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn timeline`

Show memory timeline grouped by day

```
cairn timeline [-h] [--days DAYS] [--json]
```

| Argument | Description |
|---|---|
| `--days` `DAYS` | Number of days to show (default: 7) |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn setup`

Set up Cairn: download model, initialize DB

```
cairn setup [-h] [--download-model] [--client {claude-code,claude-desktop,cursor,windsurf,cline,codex,antigravity,venv}] [--dry-run] [--hooks-only]
```

| Argument | Description |
|---|---|
| `--download-model` | Eagerly download the intended embedder + reranker now (verified). Without this, the embedder auto-downloads on first use. |
| `--client` | Configure a specific client (MCP registration, hooks) (one of `claude-code`, `claude-desktop`, `cursor`, `windsurf`, `cline`, `codex`, `antigravity`, `venv`) |
| `--dry-run` | Show what would change without writing any files |
| `--hooks-only` | Configure hooks and CLAUDE.md WITHOUT MCP server (saves ~600MB RAM per session) |

### `cairn status`

Show memory count, store size, model status

```
cairn status [-h] [--json]
```

| Argument | Description |
|---|---|
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn doctor`

Verify installation: import, model, database

```
cairn doctor [-h] [--client {claude-code,claude-desktop,cursor,windsurf,cline,codex,antigravity,venv}] [--json]
```

| Argument | Description |
|---|---|
| `--client` | Include client-specific checks (MCP, hooks) (one of `claude-code`, `claude-desktop`, `cursor`, `windsurf`, `cline`, `codex`, `antigravity`, `venv`) |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn migrate-home`

Migrate legacy ~/.omega data dir to ~/.cairn (non-destructive)

```
cairn migrate-home [-h]
```

### `cairn migrate-embeddings`

Rebuild vec table + re-embed the store for the current model/dimension

```
cairn migrate-embeddings [-h] [--force]
```

| Argument | Description |
|---|---|
| `--force` | proceed even if live Cairn servers are registered |

### `cairn migrate-db`

Migrate JSON graphs to SQLite backend

```
cairn migrate-db [-h] [--force]
```

| Argument | Description |
|---|---|
| `--force` | Overwrite existing SQLite database |

### `cairn reingest`

Load store.jsonl entries into graph system

```
cairn reingest [-h]
```

### `cairn cleanup`

Archive automatic-capture noise; backfill summaries and file paths (dry run by default)

```
cairn cleanup [-h] [--apply]
```

| Argument | Description |
|---|---|
| `--apply` | Change the store (default: report only) |

### `cairn rekey-projects`

Re-key memories stored under a filesystem path to the project slug (dry run by default)

```
cairn rekey-projects [-h] [--apply] [--db DB]
```

| Argument | Description |
|---|---|
| `--apply` | Change the store (default: report only) |
| `--db` `DB` | Database file (default: $CAIRN_HOME/cairn.db) |

### `cairn compile`

Write a project's durable memories to .claude/cairn-rules.md (dry run by default)

```
cairn compile [-h] [--repo REPO] [--project PROJECT] [--write] [--max-chars MAX_CHARS]
```

| Argument | Description |
|---|---|
| `--repo` `REPO` | Repository to write into (default: current directory) |
| `--project` `PROJECT` | Project slug (default: resolved from --repo) |
| `--write` | Write the file and the CLAUDE.md import (default: print only) |
| `--max-chars` `MAX_CHARS` | Cap on the rules (default 6000) |

### `cairn consolidate`

Deduplicate, prune, and optimize memory

```
cairn consolidate [-h] [--prune-days PRUNE_DAYS]
```

| Argument | Description |
|---|---|
| `--prune-days` `PRUNE_DAYS` | Prune entries older than N days with 0 access (default: 30) |

### `cairn rollup`

Synthesize aging episodic memories into durable project_history (LLM)

```
cairn rollup [-h] [--min-age-days MIN_AGE_DAYS] [--max-windows MAX_WINDOWS] [--dry-run]
```

| Argument | Description |
|---|---|
| `--min-age-days` `MIN_AGE_DAYS` | Only roll rows older than N days (default: 30) |
| `--max-windows` `MAX_WINDOWS` | Max project-month windows per run (default: 6) |
| `--dry-run` | Print the synthesis without writing anything |

### `cairn dream`

Review the knowledge memories with the LLM, archive or shorten what two reviews agree on, or undo that

```
cairn dream [-h] [--project PROJECT] [--only ID [ID ...]] [--max-groups MAX_GROUPS] [--out OUT] [--archive REPORT REPORT | --shorten FILE [FILE ...] | --undo RUN] [--apply] [--keep ID [ID ...]]
```

| Argument | Description |
|---|---|
| `--project` `PROJECT` | Review one project's memories (default: all) |
| `--only` `ID` | Review only the groups that hold these memory ids; with --undo, restore only these |
| `--max-groups` `MAX_GROUPS` | Stop after N groups, one LLM call each (default: all) |
| `--out` `OUT` | Also write the full report to this JSON file; with --shorten, the plan |
| `--archive` `REPORT REPORT` | List the memories that both of these reports (--out) call a record |
| `--shorten` `FILE` | Two reports: write to --out the short text of each memory both call mixed. One such plan and --apply: store it |
| `--undo` `RUN` | Take back what an --archive or --shorten run did |
| `--apply` | With --archive or --shorten: change the store. No text is lost |
| `--keep` `ID` | With --archive or --shorten: leave these memories alone |

### `cairn link`

Discover and link related memories (vector-similarity edges)

```
cairn link [-h] [--hours HOURS] [--dry-run]
```

| Argument | Description |
|---|---|
| `--hours` `HOURS` | Lookback window in hours (default: 48) |
| `--dry-run` |  |

### `cairn gc`

Storage GC: re-embed hash-tainted rows, drain dead queues, VACUUM

```
cairn gc [-h]
```

### `cairn backup`

Back up cairn.db to ~/.cairn/backups/ (keeps last 5)

```
cairn backup [-h]
```

### `cairn compact`

Cluster and summarize related memories

```
cairn compact [-h] [-t {lesson_learned,decision,error_pattern,task_completion}] [--threshold THRESHOLD] [--dry-run]
```

| Argument | Description |
|---|---|
| `-t`, `--type` | Event type to compact (default: lesson_learned) (one of `lesson_learned`, `decision`, `error_pattern`, `task_completion`) |
| `--threshold` `THRESHOLD` | Similarity threshold (default: 0.60) |
| `--dry-run` | Show what would be compacted without changing data |

### `cairn stats`

Show memory type distribution and health summary

```
cairn stats [-h] [--json] [--card]
```

| Argument | Description |
|---|---|
| `--json` | Output as JSON (also: CAIRN_JSON=1) |
| `--card` | Show a shareable stats card |

### `cairn activity`

Show recent session activity overview

```
cairn activity [-h] [--days DAYS] [--json]
```

| Argument | Description |
|---|---|
| `--days` `DAYS` | Number of days to show (default: 7) |
| `--json` | Output as JSON (also: CAIRN_JSON=1) |

### `cairn logs`

Show recent hook errors from hooks.log

```
cairn logs [-h] [-n LINES]
```

| Argument | Description |
|---|---|
| `-n`, `--lines` `LINES` | Number of lines to show (default: 50) |

### `cairn validate`

Validate cairn.db integrity (SQLite + FTS5)

```
cairn validate [-h] [--repair]
```

| Argument | Description |
|---|---|
| `--repair` | Attempt to repair FTS5 index if corrupted |

### `cairn serve`

Run MCP server (stdio or HTTP daemon)

```
cairn serve [-h] [--daemon] [--no-condensed] {install,uninstall,status,migrate-config,restore-config} ...
```

| Argument | Description |
|---|---|
| `--daemon` | Run as HTTP daemon (CAIRN_TRANSPORT=http) |
| `--no-condensed` | Disable condensed mode (expose all tools individually instead of meta-tools) |

#### `cairn serve install`

Install launchd daemon and load it

```
cairn serve install [-h]
```

#### `cairn serve uninstall`

Unload and remove launchd daemon

```
cairn serve uninstall [-h]
```

#### `cairn serve status`

Check daemon status and health

```
cairn serve status [-h]
```

#### `cairn serve migrate-config`

Migrate ~/.claude.json from stdio to http

```
cairn serve migrate-config [-h]
```

#### `cairn serve restore-config`

Restore ~/.claude.json from backup

```
cairn serve restore-config [-h]
```

### `cairn proxy`

Manage jit-proxy daemon

```
cairn proxy [-h] {install,uninstall,status,migrate-config,restore-config} ...
```

#### `cairn proxy install`

Install jit-proxy launchd daemon

```
cairn proxy install [-h]
```

#### `cairn proxy uninstall`

Unload and remove jit-proxy daemon

```
cairn proxy uninstall [-h]
```

#### `cairn proxy status`

Check jit-proxy daemon status and health

```
cairn proxy status [-h]
```

#### `cairn proxy migrate-config`

Migrate ~/.claude.json jit-proxy from stdio to http

```
cairn proxy migrate-config [-h]
```

#### `cairn proxy restore-config`

Restore ~/.claude.json from backup

```
cairn proxy restore-config [-h]
```

### `cairn hooks`

Manage Claude Code hooks

```
cairn hooks [-h] {setup,path,doctor} ...
```

#### `cairn hooks setup`

Configure hooks in ~/.claude/settings.json

```
cairn hooks setup [-h]
```

#### `cairn hooks path`

Print the hooks directory path

```
cairn hooks path [-h]
```

#### `cairn hooks doctor`

Check hook configuration health

```
cairn hooks doctor [-h]
```

### `cairn remind`

Manage time-based reminders (experimental)

```
cairn remind [-h] {set,list,check,dismiss} ...
```

#### `cairn remind set`

Set a new reminder

```
cairn remind set [-h] -d DURATION [--context CONTEXT] text [text ...]
```

| Argument | Description |
|---|---|
| `text` | Reminder text |
| `-d`, `--duration` `DURATION` | Duration: 1h, 30m, 2d, 1w, 1d12h (required) |
| `--context` `CONTEXT` | Optional context for the reminder |

#### `cairn remind list`

List reminders

```
cairn remind list [-h] [--status {pending,fired,dismissed,all}]
```

| Argument | Description |
|---|---|
| `--status` | Filter by status (default: pending + fired) (one of `pending`, `fired`, `dismissed`, `all`) |

#### `cairn remind check`

Check for due reminders

```
cairn remind check [-h] [--notify]
```

| Argument | Description |
|---|---|
| `--notify` | Send macOS notification for due reminders |

#### `cairn remind dismiss`

Dismiss a reminder

```
cairn remind dismiss [-h] reminder_id
```

| Argument | Description |
|---|---|
| `reminder_id` | Reminder ID to dismiss |

### `cairn export-obsidian`

Export memories as Obsidian-compatible markdown files

```
cairn export-obsidian [-h] [--output-dir OUTPUT_DIR] [--project PROJECT] [--limit LIMIT]
```

| Argument | Description |
|---|---|
| `--output-dir` `OUTPUT_DIR` | Root directory for exported vault (default: ./cairn-vault) |
| `--project` `PROJECT` | Only export memories for this project |
| `--limit` `LIMIT` | Max memories to export (default: all) |

### `cairn eval-retrieval`

Evaluate retrieval quality with probe queries

```
cairn eval-retrieval [-h] [--sample-size SAMPLE_SIZE] [--top-k TOP_K] [--judge] [--model MODEL] [--seed SEED] [--output OUTPUT] [--json] [--build-probes] [--probes PROBES] [--from-query-log] [--rejudge PROBES] [--ab VAR=VAL_A|VAL_B]
```

| Argument | Description |
|---|---|
| `--sample-size` `SAMPLE_SIZE` | Number of memories to probe (default: 20) |
| `--top-k` `TOP_K` | Results per probe (default: 5) |
| `--judge` | Use LLM to generate queries and score relevance |
| `--model` `MODEL` | LLM model for judge mode (default `claude-haiku-4-5-20251001`) |
| `--seed` `SEED` | Random seed for reproducible sampling (default: 42) |
| `--output` `OUTPUT` | Save JSON report to this path |
| `--json` | Output as JSON to stdout (also: CAIRN_JSON=1) |
| `--build-probes` | Build a frozen judged probe set (v2, needs LLM provider) and exit |
| `--probes` `PROBES` | Run eval v2 against a frozen probe-set JSON (provider-free) |
| `--from-query-log` | With --build-probes: source topics from real logged queries (replay) |
| `--rejudge` `PROBES` | Re-grade a frozen probe set with the configured judge (same questions, new answer key) |
| `--ab` `VAR=VAL_A|VAL_B` | Paired A/B over one env knob on the probe set (e.g. CAIRN_CROSS_ENCODER=1\|0) + sign test |

### `cairn eval-context-packet`

Evaluate task-aware context packet quality

```
cairn eval-context-packet [-h] [--sample-size SAMPLE_SIZE] [--budget-tokens BUDGET_TOKENS] [--mode {before_edit,planning,debug,review,command}] [--seed SEED] [--output OUTPUT] [--probe-cache PROBE_CACHE] [--json]
```

| Argument | Description |
|---|---|
| `--sample-size` `SAMPLE_SIZE` | Number of memories to probe (default: 20) |
| `--budget-tokens` `BUDGET_TOKENS` | Packet budget in approximate tokens (default `800`) |
| `--mode` | (one of `before_edit`, `planning`, `debug`, `review`, `command`; default `before_edit`) |
| `--seed` `SEED` | Random seed for reproducible sampling (default `42`) |
| `--output` `OUTPUT` | Save JSON report to this path |
| `--probe-cache` `PROBE_CACHE` | Load/save fixed packet probe cache |
| `--json` | Output as JSON |

### `cairn backfill-context-packet`

Preview or apply context packet miss edge backfill

```
cairn backfill-context-packet [-h] --report REPORT [--threshold THRESHOLD] [--max-connections-per-source MAX_CONNECTIONS_PER_SOURCE] [--max-edges MAX_EDGES] [--event-types EVENT_TYPES] [--apply] [--output OUTPUT] [--json]
```

| Argument | Description |
|---|---|
| `--report` `REPORT` | Context packet eval JSON report (required) |
| `--threshold` `THRESHOLD` | Similarity threshold (default `0.72`) |
| `--max-connections-per-source` `MAX_CONNECTIONS_PER_SOURCE` | (default `1`) |
| `--max-edges` `MAX_EDGES` | (default `10`) |
| `--event-types` `EVENT_TYPES` | Comma-separated source event types to consider |
| `--apply` | Write edges. |
| `--output` `OUTPUT` | Save backfill manifest JSON |
| `--json` | Output as JSON |

### `cairn diagnose-context-packet`

Explain context packet misses from an eval report

```
cairn diagnose-context-packet [-h] --report REPORT [--limit LIMIT] [--include-hits] [--output OUTPUT] [--json]
```

| Argument | Description |
|---|---|
| `--report` `REPORT` | Context packet eval JSON report (required) |
| `--limit` `LIMIT` | Max probes to diagnose (default `10`) |
| `--include-hits` | Diagnose hits as well as misses |
| `--output` `OUTPUT` | Save diagnosis JSON |
| `--json` | Output as JSON |

### `cairn maintain-context-packet`

Run packet eval plus capped miss backfill.

```
cairn maintain-context-packet [-h] --artifact-prefix ARTIFACT_PREFIX [--sample-size SAMPLE_SIZE] [--budget-tokens BUDGET_TOKENS] [--mode {before_edit,planning,debug,review,command}] [--seed SEED] [--probe-cache PROBE_CACHE] [--threshold THRESHOLD] [--max-connections-per-source MAX_CONNECTIONS_PER_SOURCE] [--max-edges MAX_EDGES] [--event-types EVENT_TYPES] [--apply] [--re-eval] [--json]
```

| Argument | Description |
|---|---|
| `--artifact-prefix` `ARTIFACT_PREFIX` | Prefix for before/backfill/after artifacts (required) |
| `--sample-size` `SAMPLE_SIZE` | (default `20`) |
| `--budget-tokens` `BUDGET_TOKENS` | (default `800`) |
| `--mode` | (one of `before_edit`, `planning`, `debug`, `review`, `command`; default `before_edit`) |
| `--seed` `SEED` | (default `42`) |
| `--probe-cache` `PROBE_CACHE` | Load/save fixed packet probe cache |
| `--threshold` `THRESHOLD` | (default `0.72`) |
| `--max-connections-per-source` `MAX_CONNECTIONS_PER_SOURCE` | (default `1`) |
| `--max-edges` `MAX_EDGES` | (default `10`) |
| `--event-types` `EVENT_TYPES` | Comma-separated source event types to consider |
| `--apply` | Write edges |
| `--re-eval` | Run an after eval when --apply is used |
| `--json` | Output as JSON |
