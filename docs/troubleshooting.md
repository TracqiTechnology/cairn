# Troubleshooting

Common issues and solutions when using Cairn.

---

## Model Download Fails

**Symptom**: First query hangs or errors with "Failed to download model" or connection timeout.

**Cause**: Cairn downloads the `gte-modernbert-base` ONNX embedding model (about 570 MB) to `~/.cache/cairn/models/gte-modernbert-base-onnx/` (`CAIRN_CACHE` moves the cache). It tries the release assets of the Cairn repository first and falls back to Hugging Face. Every file is checked against a pinned sha256, so a corrupt or wrong download is refused. The cross-encoder reranker (`ms-marco-MiniLM-L-6-v2`, about 91 MB) downloads separately on first use.

**Solutions**:

1. **Proxy or firewall**: If behind a corporate proxy, set `HTTPS_PROXY` before starting the MCP server:
   ```bash
   export HTTPS_PROXY=http://proxy.example.com:8080
   ```

2. **Disk space**: Ensure at least 1 GB free in `~/.cache/cairn/`.

3. **Manual download**: Download `model.onnx`, `config.json`, `tokenizer_config.json` and `tokenizer.json` for [`Alibaba-NLP/gte-modernbert-base`](https://huggingface.co/Alibaba-NLP/gte-modernbert-base) (`model.onnx` is in the `onnx/` folder) and place them in `~/.cache/cairn/models/gte-modernbert-base-onnx/`. Then run `cairn setup --download-model`. It skips files that already match their checksum, refuses any that do not, and writes the pooling sidecar the model needs.

4. **Verify with doctor**: Run `cairn doctor` to check model status.

---

## ONNX Runtime Not Found

**Symptom**: `ImportError: onnxruntime not found` or embedding generation fails.

**Cause**: The `onnxruntime` package is missing from your Python environment.

**Solution**:

```bash
pip install onnxruntime
```

`onnxruntime` is a base dependency of Cairn, so reinstalling the package restores it:

```bash
pip install --force-reinstall "cairn-memory[server]"
```

Note: CoreML acceleration is intentionally disabled due to a memory leak in Apple's ANE runtime. CPU-only inference is used.

---

## sqlite-vec Not Available

**Symptom**: Warning about "sqlite-vec not available, using hash-based fallback" or degraded search quality.

**Cause**: The `sqlite-vec` extension (used for vector similarity search) isn't installed or can't be loaded.

**Impact**: Cairn falls back to hash-based approximate nearest neighbors. Search still works but with lower accuracy for semantic queries.

**Solution**:

```bash
pip install sqlite-vec
```

If `pip install` fails (e.g., no wheel for your platform), Cairn will continue to function with the fallback. Run `cairn doctor` to verify the status.

---

## High Memory Use

**Symptom**: `cairn_health` reports a "critical" RSS, or a system monitor shows a Cairn process using more than 1 GB.

**Cause**: This is expected, not a leak. The ONNX embedding model loads on the first semantic query, and a process that has loaded it takes about 1.2 to 1.6 GB. Each stdio session starts its own server and loads its own copy.

**Solutions**:

1. **Share one server**: On macOS, run a single HTTP daemon under launchd (`cairn serve install`) so every session shares one embedder. See the README for the setup.
2. **Let it unload**: A stdio server unloads the model after 10 minutes without a query. `CAIRN_EMBED_IDLE_TIMEOUT_S` changes that. The HTTP daemon keeps it loaded for 12 hours by default.
3. **Raise the health thresholds**: The `cairn_health` defaults are 350 MB (warn) and 800 MB (critical), which a loaded embedder exceeds. Pass `warn_mb` and `critical_mb` to match your setup.
4. **Process limit**: A server that grows past its RSS limit exits so the client can restart it. The default is 3072 MB for stdio and 8192 MB for the HTTP daemon; `CAIRN_RSS_LIMIT_MB` overrides it.

**When to worry**: If RSS keeps growing with no activity, file a bug report with the output of `cairn_health`.

---

## Database Locked

**Symptom**: `sqlite3.OperationalError: database is locked`

**Cause**: Multiple processes are trying to write to `~/.cairn/cairn.db` simultaneously. SQLite handles concurrent reads but serializes writes.

**Solutions**:

1. **Check for stuck processes**:
   ```bash
   ps aux | grep cairn
   ```
   Kill any orphaned Cairn server processes.

2. **WAL mode**: Cairn uses WAL mode by default, which allows concurrent reads during writes. If your database isn't in WAL mode:
   ```bash
   cairn doctor
   ```
   This will report the journal mode and fix it if needed.

---

## Hook Server Not Running

**Symptom**: Claude Code hooks don't surface memories (no `[MEMORY]` blocks after edits or prompts).

**Cause**: The hook server runs inside the Cairn MCP server (the HTTP daemon or a stdio session) and listens on a Unix domain socket, `~/.cairn/hook.sock`. If that server is not running, or died without cleaning up the socket, the hook client skips surfacing.

**Solutions**:

1. **Check status**:
   ```bash
   cairn hooks doctor
   cairn doctor
   ```
   `cairn doctor` reports whether the surface hook is wired and whether `hook.sock` is present. `cairn hooks doctor` checks the hook configuration.

2. **Restart the server**: Restart your agent client so it relaunches the stdio server. If you run the HTTP daemon, check it with `cairn serve status` and reinstall it with `cairn serve install` (macOS launchd).

3. **Stale socket**: If the server is stopped and `~/.cairn/hook.sock` is still there, remove it and start the server again:
   ```bash
   rm ~/.cairn/hook.sock
   ```

Note: Hooks fail open. If the socket is unreachable, Claude Code continues working normally and you only lose automatic memory surfacing until the server is back.

---

## Setup Issues

For initial setup problems, run the diagnostic tool:

```bash
cairn doctor
```

This checks:
- Python version compatibility
- Required and optional dependencies
- Database status and schema version
- Model availability
- Hook server status
- Disk space and permissions
