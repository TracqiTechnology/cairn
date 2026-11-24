"""A configured LLM that stops answering must be loud.

For a month a rejected API key turned enrichment, rollups and session digests
into no-ops. Every failure was logged at DEBUG, every job still advanced its
marker, and nothing anywhere said so.
"""
import json
import logging
import time

import pytest

import cairn.llm as llm

SECRET = "AQ.test-secret-key-000000000000000000000000"


@pytest.fixture(autouse=True)
def _fresh_llm(tmp_cairn_dir, monkeypatch):
    for var in ("CAIRN_LLM_PROVIDER", "CAIRN_LLM_MODEL_FAST", "CAIRN_LLM_MODEL_STANDARD",
                "CAIRN_LLM_BASE_URL", "CAIRN_LLM_API_KEY", "CAIRN_LLM_MAX_RPM"):
        monkeypatch.delenv(var, raising=False)
    llm.reset_clients()
    llm.reset_health()
    yield
    llm.reset_clients()
    llm.reset_health()


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", SECRET)


def _fail_with(monkeypatch, message):
    def boom(*args, **kwargs):
        raise RuntimeError(message)
    monkeypatch.setattr(llm, "_complete_openai", boom)


def _succeed_with(monkeypatch, text="ok"):
    monkeypatch.setattr(llm, "_complete_openai", lambda *a, **k: text)


def _warnings(caplog):
    return [r for r in caplog.records if r.name == "cairn.llm" and r.levelno >= logging.WARNING]


class TestFailureIsVisible:
    def test_provider_error_is_logged_at_warning(self, gemini, monkeypatch, caplog):
        _fail_with(monkeypatch, "Error code: 401 - API key not valid")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            assert llm.llm_complete("hello", "system") == ""
        warnings = _warnings(caplog)
        assert len(warnings) == 1
        text = warnings[0].getMessage()
        assert "gemini" in text and "401" in text

    def test_the_key_never_reaches_the_log_or_the_health_file(self, gemini, monkeypatch, caplog, tmp_cairn_dir):
        _fail_with(monkeypatch, f"401 Unauthorized for key {SECRET}")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            llm.llm_complete("hello", "system")
        assert SECRET not in caplog.text
        assert SECRET not in (tmp_cairn_dir / "llm-health.json").read_text()

    def test_a_dead_provider_does_not_flood_the_log(self, gemini, monkeypatch, caplog):
        _fail_with(monkeypatch, "Error code: 401 - API key not valid")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            for _ in range(25):
                llm.llm_complete("hello", "system")
        assert len(_warnings(caplog)) == 1

    def test_empty_completion_is_a_failure(self, gemini, monkeypatch, caplog):
        """Reasoning models can spend the whole token budget before emitting text."""
        _succeed_with(monkeypatch, "")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            assert llm.llm_complete("hello", "system") == ""
        assert len(_warnings(caplog)) == 1
        assert llm.get_health()["consecutive_failures"] == 1

    def test_keyless_install_stays_silent(self, monkeypatch, caplog):
        """No key is the documented way to run without LLM features: not an error."""
        monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            assert llm.llm_complete("hello", "system") == ""
        assert _warnings(caplog) == []
        assert llm.is_configured() is False
        assert llm.get_health()["consecutive_failures"] == 0


class TestHealthState:
    def test_failure_then_recovery_is_recorded(self, gemini, monkeypatch, tmp_cairn_dir):
        assert llm.is_configured() is True
        _fail_with(monkeypatch, "Error code: 401 - API key not valid")
        llm.llm_complete("hello", "system")
        llm.llm_complete("hello", "system")

        on_disk = json.loads((tmp_cairn_dir / "llm-health.json").read_text())
        assert on_disk["status"] == "failing"
        assert on_disk["consecutive_failures"] >= 1
        assert on_disk["provider"] == "gemini"
        assert "401" in on_disk["last_error"]
        assert llm.get_health()["consecutive_failures"] == 2

        _succeed_with(monkeypatch, "pong")
        assert llm.llm_complete("hello", "system") == "pong"
        on_disk = json.loads((tmp_cairn_dir / "llm-health.json").read_text())
        assert on_disk["status"] == "ok"
        assert on_disk["consecutive_failures"] == 0
        assert on_disk["last_success_at"]

    def test_recovery_is_announced_once(self, gemini, monkeypatch, caplog):
        _fail_with(monkeypatch, "Error code: 503 - high demand")
        llm.llm_complete("hello", "system")
        _succeed_with(monkeypatch, "pong")
        with caplog.at_level(logging.INFO, logger="cairn.llm"):
            llm.llm_complete("hello", "system")
            llm.llm_complete("hello", "system")
        recovered = [r for r in caplog.records if "recovered" in r.getMessage()]
        assert len(recovered) == 1


class TestRateLimit:
    def test_calls_are_spaced_to_the_configured_rpm(self, gemini, monkeypatch):
        """Free tiers cap requests per minute; a 50-row enrichment batch must not trip it."""
        monkeypatch.setenv("CAIRN_LLM_MAX_RPM", "600")  # one call per 0.1 s
        _succeed_with(monkeypatch, "pong")
        started = time.monotonic()
        for _ in range(4):
            assert llm.llm_complete("hello", "system") == "pong"
        assert time.monotonic() - started >= 0.28

    def test_no_limit_by_default(self, gemini, monkeypatch):
        _succeed_with(monkeypatch, "pong")
        started = time.monotonic()
        for _ in range(20):
            llm.llm_complete("hello", "system")
        assert time.monotonic() - started < 1.0


class TestSchedulerDoesNotHideADeadProvider:
    @pytest.fixture
    def sched(self, monkeypatch):
        import cairn.embedding as emb
        import cairn.scheduler as scheduler
        monkeypatch.setattr(emb, "generate_embedding", lambda *a, **kw: [0.1])
        monkeypatch.setattr(emb, "is_embedding_degraded", lambda: False)
        for job in scheduler.JOBS:
            if job.name not in ("enrich", "rollup"):
                monkeypatch.setattr(scheduler, job.fn_name, lambda: None)
        return scheduler

    def _pending_enrichment(self, monkeypatch, status, updated=0):
        import cairn.bridge as bridge
        import cairn.enrichment as enrichment
        import cairn.rollup as rollup
        monkeypatch.setattr(bridge, "_get_store", lambda: object())
        monkeypatch.setattr(enrichment, "enrich_pending", lambda store, limit=50: {
            "status": status, "updated": updated, "skipped_empty": 3, "skipped_young": 0, "candidates": 40})
        monkeypatch.setattr(rollup, "rollup_pending", lambda store, **kw: {
            "windows_rolled": 0, "rows_rolled": 0, "skipped_llm": 0, "windows": []})

    def test_enrich_marker_is_not_consumed_while_the_provider_is_down(
            self, sched, gemini, monkeypatch, tmp_cairn_dir, caplog):
        self._pending_enrichment(monkeypatch, status="no_llm")
        with caplog.at_level(logging.WARNING, logger="cairn.scheduler"):
            ran = sched.run_due_jobs()
        assert "enrich" not in ran
        assert not (tmp_cairn_dir / "last-enrich").exists(), "a failed enrichment run must be retried"
        assert any("enrich" in r.getMessage() and "LLM" in r.getMessage() for r in caplog.records)

    def test_rollup_marker_is_not_consumed_when_every_window_came_back_empty(
            self, sched, gemini, monkeypatch, tmp_cairn_dir):
        import cairn.rollup as rollup
        self._pending_enrichment(monkeypatch, status="ok", updated=1)
        monkeypatch.setattr(rollup, "rollup_pending", lambda store, **kw: {
            "windows_rolled": 0, "rows_rolled": 0, "skipped_llm": 4, "windows": []})
        ran = sched.run_due_jobs()
        assert "rollup" not in ran
        assert not (tmp_cairn_dir / "last-rollup").exists()

    def test_keyless_install_runs_the_job_as_a_noop(self, sched, monkeypatch, tmp_cairn_dir):
        """Without a provider the job has nothing to retry; it must not spin every tick."""
        self._pending_enrichment(monkeypatch, status="no_llm")
        ran = sched.run_due_jobs()
        assert "enrich" in ran
        assert (tmp_cairn_dir / "last-enrich").exists()

    def test_working_provider_consumes_the_marker(self, sched, gemini, monkeypatch, tmp_cairn_dir):
        self._pending_enrichment(monkeypatch, status="ok", updated=12)
        ran = sched.run_due_jobs()
        assert "enrich" in ran and "rollup" in ran
