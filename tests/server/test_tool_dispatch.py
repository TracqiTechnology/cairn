"""Tool calls must not hold up the daemon.

Handlers are ``async def`` around blocking work, and the daemon used to await
them on its event loop: one query stopped every other session, /health included,
until it finished. Nothing here measures time. Each test parks a handler on an
event that only another part of the server can set, so a server that still
blocks fails on the wait, however loaded the machine is.
"""
import asyncio
import threading
import time

import pytest

WAIT_S = 10


@pytest.fixture
def server(tmp_cairn_dir):
    from cairn.server import mcp_server

    return mcp_server


def _text(content):
    return content[0].text


async def test_a_query_leaves_the_event_loop_free(server, monkeypatch):
    loop_ran = threading.Event()
    monkeypatch.setattr("cairn.bridge.query",
                        lambda **kw: "free" if loop_ran.wait(WAIT_S) else "blocked")

    call = asyncio.create_task(server.call_tool("cairn_query", {"query": "q"}))
    await asyncio.sleep(0)
    asyncio.get_running_loop().call_later(0.05, loop_ran.set)

    assert _text(await call) == "free"


@pytest.mark.parametrize("wrap", [False, True], ids=["direct", "through cairn_call"])
async def test_queries_run_side_by_side(server, monkeypatch, wrap):
    both_inside = threading.Barrier(2)

    def query(**kw):
        try:
            both_inside.wait(WAIT_S)
            return "together"
        except threading.BrokenBarrierError:
            return "one at a time"

    monkeypatch.setattr("cairn.bridge.query", query)
    args = {"query": "q"}
    name, args = ("cairn_call", {"tool": "cairn_query", "args": args}) if wrap else ("cairn_query", args)

    results = await asyncio.gather(server.call_tool(name, args), server.call_tool(name, args))

    assert [_text(r) for r in results] == ["together", "together"]


async def test_a_slow_store_does_not_hold_up_a_query(server, monkeypatch):
    queried = threading.Event()
    monkeypatch.setattr("cairn.bridge.store",
                        lambda **kw: "after the query" if queried.wait(WAIT_S) else "query waited")
    monkeypatch.setattr("cairn.bridge.query", lambda **kw: queried.set() or "ok")

    store = asyncio.create_task(server.call_tool(
        "cairn_store", {"content": "a ruling worth keeping", "event_type": "decision"}))
    await asyncio.sleep(0.05)
    await server.call_tool("cairn_query", {"query": "q"})

    assert "after the query" in _text(await store)


async def test_writes_run_one_at_a_time_and_in_order(server, monkeypatch):
    """store() reads neighbours, then writes, then hands its contradiction
    results over on the shared store object. Two at once would mix them up."""
    running, overlaps, order = [], [], []

    def store(**kw):
        overlaps.extend(running)
        running.append(kw["content"])
        time.sleep(0.01)
        running.remove(kw["content"])
        order.append(kw["content"])
        return "stored"

    monkeypatch.setattr("cairn.bridge.store", store)
    contents = [f"ruling number {i}" for i in range(6)]

    await asyncio.gather(*(
        server.call_tool("cairn_store", {"content": c, "event_type": "decision"}) for c in contents))

    assert overlaps == []
    assert order == contents


async def test_waiting_for_maintenance_does_not_hold_up_a_store(server, monkeypatch):
    stored = threading.Event()
    monkeypatch.setattr("cairn.bridge.consolidate",
                        lambda **kw: "after the store" if stored.wait(WAIT_S) else "store waited")
    monkeypatch.setattr("cairn.bridge.store", lambda **kw: stored.set() or "stored")

    maintain = asyncio.create_task(server.call_tool(
        "cairn_call", {"tool": "cairn_maintain", "args": {"action": "consolidate", "wait": True}}))
    await asyncio.sleep(0.05)
    await server.call_tool("cairn_store", {"content": "a ruling", "event_type": "decision"})

    assert _text(await maintain) == "after the store"


@pytest.mark.parametrize("wrap", [False, True], ids=["direct", "through cairn_call"])
async def test_a_plugin_handler_that_awaits_still_gets_the_loop(server, monkeypatch, wrap):
    async def handler(args):
        await asyncio.sleep(0)
        return {"content": [{"type": "text", "text": f"hello {args['who']}"}]}

    from cairn.server import handlers

    monkeypatch.setitem(server.HANDLERS, "plugin_tool", handler)
    monkeypatch.setitem(handlers._ALL_HANDLERS, "plugin_tool", handler)
    args = {"who": "there"}
    name, args = ("cairn_call", {"tool": "plugin_tool", "args": args}) if wrap else ("plugin_tool", args)

    assert _text(await server.call_tool(name, args)) == "hello there"


async def test_a_failing_handler_still_reports_its_error(server, monkeypatch):
    async def handler(args):
        raise RuntimeError("database is on fire")

    monkeypatch.setitem(server.HANDLERS, "cairn_stats", handler)

    assert _text(await server.call_tool("cairn_stats", {})) == "Error in cairn_stats: database is on fire"


async def test_a_memory_stored_during_a_query_is_not_cached_away(server, monkeypatch, _reset_bridge):
    """The query searched before the store and finishes after it. Its results
    are out of date, so the next identical query must search again."""
    from cairn.bridge import _get_store
    from cairn.sqlite_store import SQLiteStore

    monkeypatch.setenv("CAIRN_SKIP_EMBEDDINGS", "1")
    db = _get_store()
    db.store(content="Release signing uses the acme keystore", metadata={"event_type": "decision"},
             skip_inference=True)
    rerank, stored = SQLiteStore._query_phase_cross_encode, []

    def store_meanwhile(self, ctx):
        if not stored:
            stored.append(db.store(content="Release signing moved to the globex keystore",
                                   metadata={"event_type": "decision"}, skip_inference=True))
        return rerank(self, ctx)

    monkeypatch.setattr(SQLiteStore, "_query_phase_cross_encode", store_meanwhile)
    ask = {"query": "release signing keystore"}

    assert stored == []
    await server.call_tool("cairn_query", ask)
    assert stored[0] in _text(await server.call_tool("cairn_query", ask))
