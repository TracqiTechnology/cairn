"""``cairn rekey-projects``: one-off repair for memories stored under a path.

Before the ``update_node`` fix, a decision or lesson stored through
``cairn_store(project="/path/to/checkout")`` ended up with the path in its
``project`` column and ``metadata.project``. Scoped queries match the slug, so
those memories were invisible. The command re-keys them: dry run unless
``--apply``, one line per row (old -> new), idempotent.
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from cairn import project_scope
from cairn.rekey_projects import apply_rekey, plan_rekey
from cairn.sqlite_store import SQLiteStore

RULING = (
    "Operator ruling: the beta lane may upload to TestFlight only from main. The keystore password "
    "rotates every ninety days and a feature branch must never reach the signing step."
)


@pytest.fixture(autouse=True)
def _fresh_scope_cache():
    project_scope.reset_cache()
    yield
    project_scope.reset_cache()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"},
    )


@pytest.fixture
def checkouts(tmp_path):
    main = tmp_path / "Projects" / "MxT"
    main.mkdir(parents=True)
    _git(main, "init", "-q")
    (main / "README.md").write_text("x")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    worktree = tmp_path / "Worktrees" / "sparrow"
    worktree.parent.mkdir(parents=True)
    _git(main, "worktree", "add", "-q", str(worktree), "-b", "feature")
    return main, worktree


def _add(store, content, project, event_type="decision"):
    return store.store(content=content, metadata={"event_type": event_type, "project": project},
                       skip_inference=True)


def _force_path(store, node_id, raw, *, column=True, meta=True):
    """Write the row the way the buggy daemon did."""
    with store._lock:
        if column:
            store._conn.execute("UPDATE memories SET project = ? WHERE node_id = ?", (raw, node_id))
        if meta:
            store._conn.execute(
                "UPDATE memories SET metadata = json_set(metadata, '$.project', ?) WHERE node_id = ?",
                (raw, node_id))
        store._commit()


def _row(db, node_id):
    row = db.execute("SELECT project, metadata FROM memories WHERE node_id = ?", (node_id,)).fetchone()
    return row[0], json.loads(row[1]).get("project")


@pytest.fixture
def seeded(tmp_cairn_dir, checkouts):
    """A store holding path-valued rows next to correct ones. Returns (db_path, ids)."""
    main, worktree = checkouts
    db_path = tmp_cairn_dir / "rekey.db"
    store = SQLiteStore(db_path=db_path)
    try:
        ids = {
            "main": _add(store, RULING, "placeholder-a"),
            "worktree": _add(store, RULING + " Second ruling.", "placeholder-b", "lesson_learned"),
            "gone": _add(store, RULING + " Third ruling.", "placeholder-c", "constraint"),
            "root": _add(store, RULING + " Fourth ruling.", "placeholder-d"),
            "meta_only": _add(store, RULING + " Fifth ruling.", "mxt"),
            "slug": _add(store, RULING + " Sixth ruling.", "billfold-web"),
            "unscoped": _add(store, RULING + " Seventh ruling.", "placeholder-f"),
        }
        _force_path(store, ids["main"], str(main))
        _force_path(store, ids["worktree"], str(worktree))
        _force_path(store, ids["gone"], "/Volumes/dev-storage/Developer/Worktrees/billfold-web")
        _force_path(store, ids["root"], "/")
        _force_path(store, ids["meta_only"], str(main), column=False)
        with store._lock:
            store._conn.execute(
                "UPDATE memories SET project = NULL, metadata = json_remove(metadata, '$.project') "
                "WHERE node_id = ?", (ids["unscoped"],))
            store._commit()
    finally:
        store.close()
    return db_path, ids


def _connect(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def test_plan_lists_each_path_valued_row_with_old_and_new(seeded, checkouts):
    db_path, ids = seeded
    main, worktree = checkouts
    conn = _connect(db_path)
    try:
        plan = {p["node_id"]: p for p in plan_rekey(conn)}
    finally:
        conn.close()
    assert set(plan) == {ids["main"], ids["worktree"], ids["gone"], ids["root"], ids["meta_only"]}
    assert (plan[ids["main"]]["old"], plan[ids["main"]]["new"]) == (str(main), "mxt")
    assert (plan[ids["worktree"]]["old"], plan[ids["worktree"]]["new"]) == (str(worktree), "mxt")
    assert plan[ids["gone"]]["new"] == "billfold-web"
    assert plan[ids["root"]]["new"] is None  # "/" is not a project
    assert plan[ids["meta_only"]]["new"] == "mxt"


def test_plan_reads_only(seeded):
    db_path, ids = seeded
    conn = _connect(db_path)
    try:
        before = conn.execute("SELECT node_id, project, metadata FROM memories ORDER BY id").fetchall()
        plan_rekey(conn)
        after = conn.execute("SELECT node_id, project, metadata FROM memories ORDER BY id").fetchall()
    finally:
        conn.close()
    assert before == after


def test_apply_rekeys_column_and_metadata(seeded):
    db_path, ids = seeded
    conn = _connect(db_path)
    try:
        assert apply_rekey(conn, plan_rekey(conn)) == 5
        assert _row(conn, ids["main"]) == ("mxt", "mxt")
        assert _row(conn, ids["worktree"]) == ("mxt", "mxt")
        assert _row(conn, ids["gone"]) == ("billfold-web", "billfold-web")
        assert _row(conn, ids["root"]) == (None, None)
        assert _row(conn, ids["meta_only"]) == ("mxt", "mxt")
        # Rows that were already right are untouched.
        assert _row(conn, ids["slug"]) == ("billfold-web", "billfold-web")
        assert _row(conn, ids["unscoped"]) == (None, None)
    finally:
        conn.close()


def test_apply_is_idempotent(seeded):
    db_path, _ = seeded
    conn = _connect(db_path)
    try:
        apply_rekey(conn, plan_rekey(conn))
        assert plan_rekey(conn) == []
        assert apply_rekey(conn, plan_rekey(conn)) == 0
    finally:
        conn.close()


def test_apply_changes_nothing_else_and_keeps_search_working(seeded):
    db_path, ids = seeded
    conn = _connect(db_path)
    try:
        before = {r[0]: r[1:] for r in conn.execute(
            "SELECT node_id, content, event_type, created_at, entity_id, content_hash FROM memories")}
        meta_before = {r[0]: json.loads(r[1]) for r in conn.execute("SELECT node_id, metadata FROM memories")}
        apply_rekey(conn, plan_rekey(conn))
        after = {r[0]: r[1:] for r in conn.execute(
            "SELECT node_id, content, event_type, created_at, entity_id, content_hash FROM memories")}
        meta_after = {r[0]: json.loads(r[1]) for r in conn.execute("SELECT node_id, metadata FROM memories")}
        assert before == after
        for node_id, meta in meta_before.items():
            expected = dict(meta)
            expected.pop("project", None)
            got = dict(meta_after[node_id])
            got.pop("project", None)
            assert got == expected, node_id
        # The full-text index is untouched and a scoped match finds the re-keyed rows.
        hits = {r[0] for r in conn.execute(
            "SELECT m.node_id FROM memories m JOIN memories_fts f ON f.rowid = m.id "
            "WHERE memories_fts MATCH 'keystore' AND LOWER(m.project) = 'mxt'")}
        assert {ids["main"], ids["worktree"], ids["meta_only"]} <= hits
    finally:
        conn.close()


def test_apply_rolls_back_on_failure(seeded, monkeypatch):
    db_path, ids = seeded
    conn = _connect(db_path)
    try:
        plan = plan_rekey(conn)
        calls = {"n": 0}
        real = json.dumps

        def flaky(obj, *a, **k):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("boom")
            return real(obj, *a, **k)

        monkeypatch.setattr("cairn.rekey_projects.json.dumps", flaky)
        with pytest.raises(RuntimeError):
            apply_rekey(conn, plan)
        monkeypatch.undo()
        assert len(plan_rekey(conn)) == len(plan)  # nothing was half-applied
    finally:
        conn.close()


def _run_cli(*argv, home):
    env = {**os.environ, "CAIRN_HOME": str(home), "CAIRN_ENCRYPT": "0",
           "PYTHONPATH": str(Path(__file__).parent.parent / "src")}
    return subprocess.run([sys.executable, "-m", "cairn", *argv], capture_output=True, text=True,
                          env=env, timeout=120)


def test_cli_dry_run_prints_old_and_new_and_changes_nothing(seeded, checkouts):
    db_path, ids = seeded
    main, _ = checkouts
    proc = _run_cli("rekey-projects", "--db", str(db_path), home=db_path.parent)
    assert proc.returncode == 0, proc.stderr
    assert "dry run" in proc.stdout.lower()
    assert f"{main} -> mxt" in proc.stdout or f"{main.resolve()} -> mxt" in proc.stdout
    assert ids["main"] in proc.stdout
    assert "/ -> (none)" in proc.stdout
    conn = _connect(db_path)
    try:
        assert len(plan_rekey(conn)) == 5
    finally:
        conn.close()


def test_cli_apply_rekeys_and_a_second_run_finds_nothing(seeded):
    db_path, ids = seeded
    proc = _run_cli("rekey-projects", "--db", str(db_path), "--apply", home=db_path.parent)
    assert proc.returncode == 0, proc.stderr
    conn = _connect(db_path)
    try:
        assert plan_rekey(conn) == []
        assert _row(conn, ids["main"]) == ("mxt", "mxt")
    finally:
        conn.close()
    again = _run_cli("rekey-projects", "--db", str(db_path), "--apply", home=db_path.parent)
    assert again.returncode == 0, again.stderr
    assert "nothing to re-key" in again.stdout.lower()


def test_cli_missing_database_is_an_error(tmp_path):
    proc = _run_cli("rekey-projects", "--db", str(tmp_path / "nope.db"), home=tmp_path)
    assert proc.returncode == 1
    assert "not found" in (proc.stdout + proc.stderr).lower()
