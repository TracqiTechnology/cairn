"""A server must be able to load its own default model without killing itself."""
import importlib
import sys


def _load(monkeypatch, transport):
    monkeypatch.delenv("CAIRN_RSS_LIMIT_MB", raising=False)
    monkeypatch.delenv("CAIRN_EMBED_IDLE_TIMEOUT_S", raising=False)
    if transport:
        monkeypatch.setenv("CAIRN_TRANSPORT", transport)
    else:
        monkeypatch.delenv("CAIRN_TRANSPORT", raising=False)
    sys.modules.pop("cairn.server.mcp_server", None)
    return importlib.import_module("cairn.server.mcp_server")


def test_stdio_limit_leaves_room_for_the_default_embedder(monkeypatch):
    """The default embedder alone needs up to 1.6 GB; the old 1 GB cap made
    every stdio server exit ~15 s after start."""
    server = _load(monkeypatch, None)
    try:
        limit_mb = server._RSS_LIMIT_BYTES // (1024 * 1024)
        assert limit_mb >= 1.5 * server.EMBEDDER_PEAK_RSS_MB
        assert server.default_rss_limit_mb("stdio") == limit_mb
    finally:
        sys.modules.pop("cairn.server.mcp_server", None)


def test_explicit_limit_still_wins(monkeypatch):
    monkeypatch.setenv("CAIRN_RSS_LIMIT_MB", "512")
    sys.modules.pop("cairn.server.mcp_server", None)
    server = importlib.import_module("cairn.server.mcp_server")
    try:
        assert server._RSS_LIMIT_BYTES == 512 * 1024 * 1024
    finally:
        sys.modules.pop("cairn.server.mcp_server", None)


def test_http_daemon_keeps_its_embedder_warm(monkeypatch):
    import os

    import cairn.embedding as embedding
    server = _load(monkeypatch, "http")
    try:
        assert int(os.environ["CAIRN_EMBED_IDLE_TIMEOUT_S"]) >= 3600
        assert embedding._idle_timeout_s() >= 3600, "embedding must read the timeout at use"
    finally:
        sys.modules.pop("cairn.server.mcp_server", None)
        os.environ.pop("CAIRN_EMBED_IDLE_TIMEOUT_S", None)
        os.environ["CAIRN_EMBED_IDLE_TIMEOUT_S"] = "86400"  # conftest's suite-wide pin


def test_stdio_server_keeps_the_short_idle_unload(monkeypatch):
    import cairn.embedding as embedding
    monkeypatch.delenv("CAIRN_EMBED_IDLE_TIMEOUT_S", raising=False)
    assert embedding._idle_timeout_s() == 600


def test_the_daemon_reranks_within_a_time_limit(monkeypatch, tmp_cairn_dir):
    """The daemon used to switch the cross-encoder off at startup, on the grounds
    that it needed 2 GB. That was an earlier model; on the frozen probe set the
    current 91 MB one is the difference between MRR 0.67 and 0.87."""
    import asyncio
    import os

    from cairn.server import hook_server

    # Set, then unset: main() writes these, and monkeypatch must restore them.
    for name in ("CAIRN_CROSS_ENCODER", "CAIRN_CE_BUDGET_MS",
                 "PYTORCH_MPS_HIGH_WATERMARK_RATIO", "PYTORCH_ENABLE_MPS_FALLBACK"):
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)
    server = _load(monkeypatch, "http")
    seen = {}

    async def serve(_hook_server):
        seen.update(os.environ)

    async def no_hook_server(*_args, **_kwargs):
        return None

    monkeypatch.setattr(server, "_run_http_transport", serve)
    monkeypatch.setattr(hook_server, "start_hook_server", no_hook_server)
    monkeypatch.setattr("cairn.reranker.preload_reranker_model", lambda: True)
    monkeypatch.setattr("cairn.embedding.preload_embedding_model", lambda: True)
    try:
        asyncio.run(server.main())
    finally:
        sys.modules.pop("cairn.server.mcp_server", None)

    assert seen.get("CAIRN_CROSS_ENCODER") != "0"
    assert float(seen["CAIRN_CE_BUDGET_MS"]) > 0
