"""Checks for failures that are silent by construction."""
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from cairn import health_checks as hc
from cairn.sqlite_store import SQLiteStore


def _statuses(report):
    return [c["status"] for c in report.checks]


def _days_ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


@pytest.fixture
def store(tmp_cairn_dir):
    s = SQLiteStore(db_path=tmp_cairn_dir / "cairn.db")
    yield s
    s.close()


def _backdate(store, node_id, days):
    with store._lock:
        store._conn.execute("UPDATE memories SET created_at = ? WHERE node_id = ?",
                            (_days_ago(days), node_id))
        store._commit()


class TestLlm:
    def test_no_activity_is_ok(self, tmp_cairn_dir):
        report = hc.CollectingReport()
        hc.check_llm(report)
        assert _statuses(report) == ["ok"]

    def test_long_dead_provider_is_an_error(self, tmp_cairn_dir):
        (tmp_cairn_dir / "llm-health.json").write_text(json.dumps({
            "status": "failing", "consecutive_failures": 412, "provider": "gemini",
            "model": "gemini-2.5-flash-lite", "last_success_at": _days_ago(33),
            "last_error": "AuthenticationError: Error code: 401 - API key not valid"}))
        report = hc.CollectingReport()
        hc.check_llm(report)
        assert _statuses(report) == ["fail"]
        assert "401" in report.checks[0]["message"]

    def test_brief_outage_is_a_warning(self, tmp_cairn_dir):
        (tmp_cairn_dir / "llm-health.json").write_text(json.dumps({
            "status": "failing", "consecutive_failures": 2, "provider": "gemini",
            "model": "gemini-3.5-flash-lite", "last_success_at": _days_ago(0.01),
            "last_error": "APIStatusError: 503 high demand"}))
        report = hc.CollectingReport()
        hc.check_llm(report)
        assert _statuses(report) == ["warn"]

    def test_healthy_provider_is_ok(self, tmp_cairn_dir):
        (tmp_cairn_dir / "llm-health.json").write_text(json.dumps({
            "status": "ok", "consecutive_failures": 0, "provider": "gemini",
            "model": "gemini-3.5-flash-lite", "last_success_at": _days_ago(0.01)}))
        report = hc.CollectingReport()
        hc.check_llm(report)
        assert _statuses(report) == ["ok"]


class TestEnrichmentBacklog:
    def _knowledge(self, store, n, enriched=False, age_days=10):
        for i in range(n):
            meta = {"event_type": "decision", "project": "acme-web"}
            if enriched:
                meta["doc2query"] = {"queries": ["q"]}
            node = store.store(
                content=f"Decision {i} {'enriched' if enriched else 'waiting'}: " + "detail " * 20 + str(i * 7919),
                metadata=meta, skip_inference=True)
            _backdate(store, node, age_days)

    def test_backlog_behind_a_dead_provider_warns(self, store):
        self._knowledge(store, 3, enriched=True)
        self._knowledge(store, hc.ENRICHMENT_BACKLOG_WARN + 5)
        report = hc.CollectingReport()
        hc.check_enrichment_backlog(report, store._conn)
        assert _statuses(report) == ["warn"]

    def test_fresh_rows_are_not_a_backlog(self, store):
        self._knowledge(store, 3, enriched=True)
        self._knowledge(store, hc.ENRICHMENT_BACKLOG_WARN + 5, age_days=0)
        report = hc.CollectingReport()
        hc.check_enrichment_backlog(report, store._conn)
        assert _statuses(report) == ["ok"]

    def test_installs_that_never_enriched_are_not_nagged(self, store):
        self._knowledge(store, hc.ENRICHMENT_BACKLOG_WARN + 5)
        report = hc.CollectingReport()
        hc.check_enrichment_backlog(report, store._conn)
        assert _statuses(report) == ["ok"]


class TestSurfacingScope:
    def _surface(self, store, project, ids, n):
        for _ in range(n):
            store.record_surfacing(query_text="q", surfacing_context="file_edit", session_id="s",
                                   project=project, surfaced_ids=ids, result_count=len(ids), top_score=1.0)

    def test_sessions_shown_foreign_memories_warn(self, store):
        """The three-month failure: a acme-web session shown only unscoped rows."""
        unscoped = [store.store(content=f"Auto-generated pattern {i}: connections discovered.",
                                metadata={"event_type": "advisor_insight"}, skip_inference=True)
                    for i in range(2)]
        with store._lock:
            store._conn.execute("UPDATE memories SET project = NULL")
            store._commit()
        self._surface(store, "acme-web", unscoped, 12)
        report = hc.CollectingReport()
        hc.check_surfacing_scope(report, store._conn)
        assert _statuses(report) == ["warn"]

    def test_sessions_shown_their_own_project_are_ok(self, store):
        own = [store.store(content=f"Web decision {i}: the detail view posts the customer id.",
                           metadata={"event_type": "decision", "project": "acme-web"},
                           skip_inference=True) for i in range(2)]
        self._surface(store, "acme-web", own, 12)
        report = hc.CollectingReport()
        hc.check_surfacing_scope(report, store._conn)
        assert _statuses(report) == ["ok"]

    def test_small_samples_are_not_judged(self, store):
        self._surface(store, "acme-web", [], 3)
        report = hc.CollectingReport()
        hc.check_surfacing_scope(report, store._conn)
        assert _statuses(report) == ["ok"]


class TestSupersessionRate:
    def test_mass_supersession_warns(self, store):
        ids = [store.store(content=f"Decision {i}: " + "words " * 12 + str(i * 104729),
                           metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
               for i in range(hc.SUPERSESSION_MIN_STORES)]
        for victim in ids[: hc.SUPERSESSION_MIN_STORES // 2]:
            store.mark_superseded(victim, superseded_by=ids[-1])
        report = hc.CollectingReport()
        hc.check_supersession_rate(report, store._conn)
        assert _statuses(report) == ["warn"]

    def test_occasional_supersession_is_normal(self, store):
        ids = [store.store(content=f"Decision {i}: " + "words " * 12 + str(i * 104729),
                           metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
               for i in range(hc.SUPERSESSION_MIN_STORES)]
        store.mark_superseded(ids[0], superseded_by=ids[-1])
        report = hc.CollectingReport()
        hc.check_supersession_rate(report, store._conn)
        assert _statuses(report) == ["ok"]


class TestScheduledJobs:
    def test_doctor_job_logs_what_is_wrong_and_keeps_the_result(self, tmp_cairn_dir, caplog):
        import cairn.scheduler as scheduler
        SQLiteStore(db_path=tmp_cairn_dir / "cairn.db").close()
        (tmp_cairn_dir / "llm-health.json").write_text(json.dumps({
            "status": "failing", "consecutive_failures": 40, "provider": "gemini", "model": "m",
            "last_success_at": _days_ago(30), "last_error": "401"}))
        with caplog.at_level(logging.WARNING, logger="cairn.scheduler"):
            scheduler._job_doctor()
        assert any("doctor:" in r.getMessage() and "LLM provider failing" in r.getMessage()
                   for r in caplog.records)
        latest = json.loads((tmp_cairn_dir / "doctor-latest.json").read_text())
        assert latest["errors"] >= 1
        assert any(c["status"] == "fail" for c in latest["checks"])

    def test_eval_job_appends_to_the_history_the_doctor_reads(self, tmp_cairn_dir, monkeypatch):
        import cairn.evaluation.retrieval_eval as retrieval_eval
        import cairn.scheduler as scheduler
        SQLiteStore(db_path=tmp_cairn_dir / "cairn.db").close()
        (tmp_cairn_dir / "eval").mkdir()
        (tmp_cairn_dir / "eval" / "probes-v2-20260101-old.json").write_text("{}")
        newest = tmp_cairn_dir / "eval" / "probes-v2-20261124-s1.json"
        newest.write_text("{}")
        import os
        os.utime(tmp_cairn_dir / "eval" / "probes-v2-20260101-old.json", (1, 1))
        seen = {}

        class _Report:
            mrr, ndcg_at_k, hit_rate, probe_count = 0.81, 0.58, 0.95, 113

        def _run(probes_path, db_path=None, top_k=5, **kw):
            seen["probes"], seen["db"] = probes_path, db_path
            assert sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM memories").fetchone()
            return _Report()

        monkeypatch.setattr(retrieval_eval, "run_evaluation_v2", _run)
        monkeypatch.setattr(retrieval_eval, "write_history_row", lambda report: seen.setdefault("row", report))
        scheduler._job_eval()
        assert seen["probes"] == str(newest)
        assert seen["db"] != str(tmp_cairn_dir / "cairn.db"), "eval must never query the live store"
        assert isinstance(seen["row"], _Report)

    def test_eval_job_without_probes_is_a_noop(self, tmp_cairn_dir):
        import cairn.scheduler as scheduler
        scheduler._job_eval()  # must not raise

    def test_new_jobs_are_scheduled(self):
        import cairn.scheduler as scheduler
        by_name = {job.name: job for job in scheduler.JOBS}
        assert by_name["eval"].interval_days == 7 and by_name["eval"].requires_idle
        assert by_name["doctor"].interval_days == 7


class TestRetrievalTrend:
    """The MRR trend must not compare runs of different probe sets."""

    def _history(self, tmp_cairn_dir, rows):
        logs = tmp_cairn_dir / "logs"
        logs.mkdir(exist_ok=True)
        (logs / "eval-history.csv").write_text(
            "date,mrr,ndcg,p_at_k,probe_version,variant\n" + "".join(
                f"2026-11-{day:02d},{mrr},0.5,0.3,{probes},default\n" for day, mrr, probes in rows))

    def _check(self, monkeypatch, tmp_cairn_dir):
        from cairn import cli
        monkeypatch.setattr(cli, "CAIRN_DIR", tmp_cairn_dir)
        report = hc.CollectingReport()
        cli._doctor_check_retrieval_trend(report)
        return report

    def test_new_probe_set_does_not_read_as_a_regression(self, tmp_cairn_dir, monkeypatch):
        self._history(tmp_cairn_dir, [(d, 0.87, "old000000000") for d in range(1, 7)]
                      + [(10, 0.62, "new000000000")])
        assert _statuses(self._check(monkeypatch, tmp_cairn_dir)) == ["ok"]

    def test_real_drop_on_one_probe_set_still_warns(self, tmp_cairn_dir, monkeypatch):
        self._history(tmp_cairn_dir, [(d, 0.87, "old000000000") for d in range(1, 7)]
                      + [(10, 0.62, "old000000000")])
        assert _statuses(self._check(monkeypatch, tmp_cairn_dir)) == ["warn"]
