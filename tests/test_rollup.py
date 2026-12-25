"""Tests for the LLM-assisted episodic rollup (fork Phase 4).

Rollup is the knowledge-first replacement for silently TTL-expiring episodic
exhaust: aging task_completions/session_summaries are synthesized (real LLM
abstraction, not sentence-picking) into one durable `project_history` memory
per project-month, linked via derived_from edges. By default the raw rows are
kept on disk as status='archived' (excluded from retrieval); setting
rollup.archive_raw=false in config.json restores the old grace-TTL deletion.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from cairn import rollup as R


def _seed(store, project="/p/force-server", days_ago=40, n_tasks=4, n_summaries=2):
    """Seed old episodic rows for one project/calendar window."""
    created = (datetime.now(timezone.utc) - timedelta(days=days_ago))
    window = created.strftime("%Y-%m")
    ids = []
    for i in range(n_tasks):
        nid = store.store(
            content=f"Completed: enrichment pipeline step {i} shipped and verified",
            metadata={"event_type": "task_completion", "project": project},
            skip_inference=True,  # deterministic seeding: no embedding dedup
        )
        ids.append(nid)
    for i in range(n_summaries):
        nid = store.store(
            content=f"Session summary {i}: worked on catalog enrichment recovery",
            metadata={"event_type": "session_summary", "project": project},
            skip_inference=True,
        )
        ids.append(nid)
    ph = ",".join("?" * len(ids))
    store._conn.execute(
        f"UPDATE memories SET created_at = ? WHERE node_id IN ({ph})",
        [created.isoformat(), *ids],
    )
    store._conn.commit()
    return window, ids


@pytest.fixture
def fake_llm(monkeypatch):
    calls = {"n": 0, "prompts": []}

    def fake(prompt, system, **kw):
        calls["n"] += 1
        calls["prompts"].append(prompt)
        return ("Force-Server June: catalog enrichment pipeline overhauled and "
                "recovered; sync-cursor race fixed; verified against dev.")

    monkeypatch.setattr(R, "llm_complete", fake)
    return calls


class TestRollup:
    def test_rollup_creates_project_history_and_expires_raw(self, store, fake_llm):
        """Explicit archive_raw=False exercises the grace-TTL deletion path."""
        window, ids = _seed(store)
        result = R.rollup_pending(store, min_age_days=30, archive_raw=False)
        assert result["windows_rolled"] == 1
        assert fake_llm["n"] == 1
        # all source contents made it into the synthesis prompt
        assert "enrichment pipeline step 0" in fake_llm["prompts"][0]

        row = store._conn.execute(
            "SELECT node_id, content, ttl_seconds, metadata FROM memories "
            "WHERE event_type = 'project_history'"
        ).fetchone()
        assert row is not None, "one durable project_history memory must be created"
        assert "catalog enrichment" in row[1]
        assert row[2] is None, "project_history must be PERMANENT (no TTL)"
        meta = json.loads(row[3])
        assert meta.get("rollup_window") == window
        assert meta.get("source_count") == len(ids)

        # derived_from edges to every source row
        n_edges = store._conn.execute(
            "SELECT count(*) FROM edges WHERE source_id = ? AND edge_type = 'derived_from'",
            (row[0],),
        ).fetchone()[0]
        assert n_edges == len(ids)

        # raw rows: marked rolled_up + short grace TTL (expire within ~15 days)
        for nid in ids:
            r = store._conn.execute(
                "SELECT ttl_seconds, created_at, metadata FROM memories WHERE node_id = ?",
                (nid,),
            ).fetchone()
            assert json.loads(r[2]).get("rolled_up"), "source rows must be marked rolled_up"
            assert r[0] is not None
            expiry = store._parse_dt(r[1]) + timedelta(seconds=r[0])
            days_left = (expiry - datetime.now(timezone.utc)).total_seconds() / 86400
            assert 0 < days_left <= 15, f"grace TTL wrong: {days_left:.1f}d left"

    def test_rollup_is_idempotent(self, store, fake_llm):
        _seed(store)
        R.rollup_pending(store, min_age_days=30)
        second = R.rollup_pending(store, min_age_days=30)
        assert second["windows_rolled"] == 0, "already-rolled windows must not re-roll"
        n_hist = store._conn.execute(
            "SELECT count(*) FROM memories WHERE event_type = 'project_history'"
        ).fetchone()[0]
        assert n_hist == 1

    def test_recent_rows_not_rolled(self, store, fake_llm):
        _seed(store, days_ago=5)  # too recent
        result = R.rollup_pending(store, min_age_days=30)
        assert result["windows_rolled"] == 0
        assert fake_llm["n"] == 0

    def test_knowledge_types_never_rolled(self, store, fake_llm):
        nid = store.store(
            content="Decision: keep weather lookups server-side",
            metadata={"event_type": "decision", "project": "/p/x"},
        )
        store._conn.execute(
            "UPDATE memories SET created_at = datetime('now','-40 days') WHERE node_id = ?",
            (nid,),
        )
        store._conn.commit()
        R.rollup_pending(store, min_age_days=30)
        r = store._conn.execute(
            "SELECT ttl_seconds, metadata FROM memories WHERE node_id = ?", (nid,)
        ).fetchone()
        assert r[0] is None and not json.loads(r[1]).get("rolled_up"), (
            "decisions are never rollup sources"
        )

    def test_dry_run_writes_nothing(self, store, fake_llm):
        _seed(store)
        result = R.rollup_pending(store, min_age_days=30, dry_run=True)
        assert result["windows_rolled"] == 1  # would have rolled
        assert store._conn.execute(
            "SELECT count(*) FROM memories WHERE event_type='project_history'"
        ).fetchone()[0] == 0
        assert store._conn.execute(
            "SELECT count(*) FROM memories WHERE json_extract(metadata,'$.rolled_up') = 1"
        ).fetchone()[0] == 0

    def test_llm_failure_skips_window_untouched(self, store, monkeypatch):
        _seed(store)
        monkeypatch.setattr(R, "llm_complete", lambda *a, **k: "")
        result = R.rollup_pending(store, min_age_days=30)
        assert result["windows_rolled"] == 0
        assert result.get("skipped_llm") == 1
        assert store._conn.execute(
            "SELECT count(*) FROM memories WHERE json_extract(metadata,'$.rolled_up') = 1"
        ).fetchone()[0] == 0, "raw rows must be untouched when synthesis fails"

    def test_archive_raw_mode(self, store, fake_llm):
        """archive_raw=True keeps raw rows on disk (status=archived, no TTL)
        instead of grace-TTL deletion — MemPalace-style verbatim fidelity
        behind the synthesis, out of the retrieval path."""
        _, ids = _seed(store)
        R.rollup_pending(store, min_age_days=30, archive_raw=True)
        for nid in ids:
            r = store._conn.execute(
                "SELECT status, ttl_seconds, metadata FROM memories WHERE node_id = ?",
                (nid,),
            ).fetchone()
            assert r[0] == "archived"
            assert r[1] is None, "archived raws must not TTL-expire"
            meta = json.loads(r[2])
            assert meta.get("rolled_up") and meta.get("archived")

    def test_archived_rows_excluded_from_query(self, store, fake_llm):
        _, ids = _seed(store)
        R.rollup_pending(store, min_age_days=30, archive_raw=True)
        results = store.query("enrichment pipeline step shipped verified", limit=10)
        got = {r.id for r in results}
        assert not (got & set(ids)), "archived raw rows must never surface in retrieval"

    def test_min_rows_threshold(self, store, fake_llm):
        _seed(store, n_tasks=1, n_summaries=0)  # below default min of 3
        result = R.rollup_pending(store, min_age_days=30)
        assert result["windows_rolled"] == 0, "tiny windows are not worth an LLM call"

    def test_default_unset_config_archives_raw(self, store, fake_llm, tmp_path, monkeypatch):
        """With no config.json, archive_raw resolves True: raw rows become
        status='archived' with no TTL, never deleted."""
        monkeypatch.setenv("CAIRN_HOME", str(tmp_path))  # empty: no config.json
        _, ids = _seed(store)
        R.rollup_pending(store, min_age_days=30)  # archive_raw unset
        for nid in ids:
            r = store._conn.execute(
                "SELECT status, ttl_seconds FROM memories WHERE node_id = ?", (nid,)
            ).fetchone()
            assert r[0] == "archived" and r[1] is None

    def test_config_false_restores_grace_ttl(self, store, fake_llm, tmp_path, monkeypatch):
        monkeypatch.setenv("CAIRN_HOME", str(tmp_path))
        (tmp_path / "config.json").write_text(json.dumps({"rollup": {"archive_raw": False}}))
        _, ids = _seed(store)
        R.rollup_pending(store, min_age_days=30)
        for nid in ids:
            r = store._conn.execute(
                "SELECT status, ttl_seconds FROM memories WHERE node_id = ?", (nid,)
            ).fetchone()
            assert r[0] != "archived" and r[1] is not None


class TestArchivedExcludedEverywhere:
    """status='archived'/'superseded' rows must be invisible to every
    direct-SQL search/browse path, not just the main query() pipeline."""

    def _archive_one(self, store):
        nid = store.store(
            content="Archived phrase-needle content about sync cursor recovery",
            metadata={"event_type": "task_completion", "project": "/p/x"},
            skip_inference=True,
        )
        store._conn.execute(
            "UPDATE memories SET status = 'archived' WHERE node_id = ?", (nid,)
        )
        store._conn.commit()
        return nid

    def test_phrase_search_excludes_archived(self, store):
        nid = self._archive_one(store)
        hits = store.phrase_search("phrase-needle")
        assert nid not in {r.id for r in hits}

    def test_browse_paths_exclude_archived(self, store):
        nid = self._archive_one(store)
        assert nid not in {r.id for r in store.get_by_type("task_completion")}
        assert nid not in {r.id for r in store.get_recent(limit=50)}
        assert nid not in {r.id for day in store.get_timeline(days=1).values() for r in day}

    def test_similar_memories_exclude_archived(self, store):
        from cairn.embedding import generate_embedding
        nid = self._archive_one(store)
        near = generate_embedding("Archived phrase-needle content about sync cursor recovery")
        assert nid not in {r.id for r in store.find_similar(near)}

    @pytest.mark.parametrize("vectors", [True, False])
    def test_search_within_a_type_excludes_archived(self, store, vectors, monkeypatch):
        nid = self._archive_one(store)
        monkeypatch.setattr(type(store), "_vector_search_enabled", property(lambda self: vectors))
        found = store.query_by_type("phrase-needle content about sync cursor recovery", "task_completion")
        assert nid not in {r.id for r in found}

    def test_context_items_exclude_archived(self, store):
        from cairn.server.context_handlers import _query_by_event_type
        nid = self._archive_one(store)
        found = _query_by_event_type(store, "task_completion", None, 10, None, "recent")
        assert nid not in {r["id"] for r in found}

    def test_a_session_start_excludes_archived(self, store, monkeypatch):
        """And hidden rows take none of the places a type has."""
        import cairn.bridge as bridge
        kept = store.store(content="Kept: the cursor resets when the account changes, because ids are per account.",
                           metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
        hidden = [store.store(content=f"Archived note number {n} about cursor recovery work",
                              metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
                  for n in range(9)]
        store._conn.executemany("UPDATE memories SET status = 'archived' WHERE node_id = ?", [(h,) for h in hidden])
        store._conn.commit()
        monkeypatch.setattr(store, "get_recent", lambda **kw: [])  # leaves the query by type
        monkeypatch.setattr(bridge, "_get_store", lambda: store)
        bridge._welcome_cache.clear()
        shown = json.dumps(bridge.welcome(), default=str)
        bridge._welcome_cache.clear()
        assert kept in shown or "Kept: the cursor" in shown
        assert "Archived note number" not in shown
