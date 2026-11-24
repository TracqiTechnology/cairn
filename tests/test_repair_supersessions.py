"""scripts/repair_supersessions.py restores only what today's policy would not hide."""
import importlib.util
import json
import math
import os
import sqlite3
import time
from pathlib import Path

import pytest
from _vec import requires_vec

from cairn.sqlite_store import EMBEDDING_DIM, SQLiteStore

pytestmark = requires_vec

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "repair_supersessions.py"
_spec = importlib.util.spec_from_file_location("repair_supersessions", _SCRIPT)
repair = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(repair)


def _unit(seed: float) -> list:
    raw = [math.sin(seed * (i + 1)) for i in range(EMBEDDING_DIM)]
    norm = math.sqrt(sum(x * x for x in raw))
    return [x / norm for x in raw]


def _at_cosine(base: list, cosine: float, seed: float) -> list:
    other = _unit(seed)
    dot = sum(b * o for b, o in zip(base, other))
    ortho = [o - dot * b for b, o in zip(base, other)]
    norm = math.sqrt(sum(x * x for x in ortho))
    sin = math.sqrt(max(0.0, 1.0 - cosine * cosine))
    return [cosine * b + sin * (o / norm) for b, o in zip(base, ortho)]


@pytest.fixture
def damaged_store(tmp_path):
    """A store carrying one wrong, one policy-valid, one cited and one manual supersession."""
    home = tmp_path / ".cairn"
    home.mkdir()
    previous = os.environ.get("CAIRN_HOME")
    os.environ["CAIRN_HOME"] = str(home)
    db = home / "t.db"
    store = SQLiteStore(db_path=db)

    def put(content, embedding, first=False, **meta):
        node = store.store(content=content, embedding=embedding, skip_inference=first,
                           metadata={"event_type": "decision", "project": "acme-web", **meta})
        time.sleep(0.01)
        return node

    ids = {}
    a, b, c, d = _unit(1.0), _unit(2.0), _unit(3.0), _unit(4.0)
    # 1. The bug: a standing rule hidden by an unrelated sibling at cosine 0.80.
    ids["wrong_old"] = put("Team rule: relevance is shown only as a score.", a, first=True)
    ids["wrong_new"] = put("Default score cutoff moved from 50 to 63.", _at_cosine(a, 0.80, 21.0))
    store.mark_superseded(ids["wrong_old"], superseded_by=ids["wrong_new"])
    # 2. A genuine update the current policy still supersedes on its own.
    ids["policy_old"] = put("Devices page PLAN, not yet implemented.", b, first=True)
    ids["policy_new"] = put("Devices page implemented.", _at_cosine(b, 0.94, 22.0))
    # 3. An explicit correction.
    ids["cited_old"] = put("emulator-5554 belongs to the CI device pool.", c, first=True)
    ids["cited_new"] = put(f"CORRECTION to {ids['cited_old']}: it is Acme's local AVD.",
                           _at_cosine(c, 0.30, 23.0))
    # 4. A manual supersession.
    ids["manual_old"] = put("Use the legacy job runner.", d, first=True)
    store.mark_superseded(ids["manual_old"], superseded_by="manual: runner retired")
    store.close()
    yield db, ids
    if previous is None:
        os.environ.pop("CAIRN_HOME", None)
    else:
        os.environ["CAIRN_HOME"] = previous


def _status(conn, node_id):
    return conn.execute("SELECT status FROM memories WHERE node_id = ?", (node_id,)).fetchone()[0]


def test_plan_restores_only_the_wrong_supersession(damaged_store):
    db, ids = damaged_store
    conn = sqlite3.connect(str(db))
    try:
        result = repair.plan(conn)
    finally:
        conn.close()
    assert result["restore"] == [ids["wrong_old"]]
    assert dict(result["keep"]) == {
        ids["policy_old"]: "policy",
        ids["cited_old"]: "explicit citation",
        ids["manual_old"]: "manual",
    }


def test_apply_reactivates_the_row_and_leaves_an_audit_trail(damaged_store):
    db, ids = damaged_store
    conn = sqlite3.connect(str(db))
    try:
        result = repair.plan(conn)
        assert repair.apply(conn, result["restore"], result["rows"]) == 1

        status, valid_until, meta = conn.execute(
            "SELECT status, valid_until, metadata FROM memories WHERE node_id = ?",
            (ids["wrong_old"],),
        ).fetchone()
        meta = json.loads(meta)
        assert (status, valid_until) == ("active", None)
        assert not {"superseded", "superseded_by", "superseded_at"} & set(meta)
        assert conn.execute(
            "SELECT COUNT(*) FROM edges WHERE edge_type = 'supersedes' AND target_id = ?",
            (ids["wrong_old"],),
        ).fetchone()[0] == 0
        reverted = conn.execute(
            "SELECT metadata FROM forgetting_log WHERE node_id = ? AND reason = 'supersession_reverted'",
            (ids["wrong_old"],),
        ).fetchone()
        assert json.loads(reverted[0])["was_superseded_by"] == ids["wrong_new"]

        for kept in ("policy_old", "cited_old", "manual_old"):
            assert _status(conn, ids[kept]) == "superseded"
        assert repair.plan(conn)["restore"] == []  # idempotent
    finally:
        conn.close()


def test_since_limits_the_review_window(damaged_store):
    db, ids = damaged_store
    conn = sqlite3.connect(str(db))
    try:
        assert repair.plan(conn, since="2999-01-01")["restore"] == []
        assert repair.plan(conn, since="2000-01-01")["restore"] == [ids["wrong_old"]]
    finally:
        conn.close()
