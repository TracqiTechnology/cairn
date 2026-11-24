"""Store-health checks that need no terminal.

`cairn doctor` already verifies that Cairn is *installed* correctly. These
checks ask whether it is still *working*: each one watches for a failure that
is silent by construction and once ran unnoticed for weeks on a real store —

* the LLM provider rejecting every call while every feature fails open,
* enrichment piling up behind it,
* ambient surfacing showing sessions memories from outside their own project,
* automatic supersession hiding a large share of what gets stored.

They are shared by the `cairn doctor` command and the daemon's weekly
``doctor`` maintenance job, which logs anything that is not ok.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

ENRICHMENT_BACKLOG_WARN = 50      # the daily enrichment batch size
ENRICHMENT_BACKLOG_AGE_DAYS = 3
SURFACING_WINDOW_DAYS = 7
SURFACING_MIN_SAMPLE = 20         # rendered memories before the ratio means anything
SURFACING_IN_PROJECT_MIN = 0.5
SUPERSESSION_WINDOW_DAYS = 7
SUPERSESSION_MIN_STORES = 20
SUPERSESSION_MAX_RATIO = 0.25


class CollectingReport:
    """Minimal stand-in for the CLI's doctor report: records, prints nothing."""

    def __init__(self) -> None:
        self.checks: List[Dict[str, str]] = []
        self.errors = 0
        self.warnings = 0

    def ok(self, msg: str) -> None:
        self.checks.append({"status": "ok", "message": msg})

    def warn(self, msg: str) -> None:
        self.warnings += 1
        self.checks.append({"status": "warn", "message": msg})

    def fail(self, msg: str) -> None:
        self.errors += 1
        self.checks.append({"status": "fail", "message": msg})

    def section(self, title: str) -> None:  # noqa: D401 - interface parity
        pass


def _iso_days_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _table_columns(conn: sqlite3.Connection, table: str) -> set:
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def check_llm(report: Any) -> None:
    """LLM provider health, from the state file the serving process maintains."""
    from cairn.llm import read_health_file

    health = read_health_file()
    if not health or health.get("status") in (None, "unknown"):
        report.ok("LLM: no provider activity recorded (keyless mode, or nothing has run yet)")
        return
    who = f"{health.get('provider')}/{health.get('model')}"
    if health.get("status") != "failing":
        report.ok(f"LLM provider healthy ({who}, last success {health.get('last_success_at')})")
        return
    failures = int(health.get("consecutive_failures") or 0)
    message = (
        f"LLM provider failing ({who}): {failures} consecutive failed call(s), "
        f"last success {health.get('last_success_at') or 'never'} — {health.get('last_error')}. "
        "Enrichment, rollups and session digests are not running."
    )
    last_ok = health.get("last_success_at") or ""
    if failures >= 3 and last_ok < _iso_days_ago(2):
        report.fail(message)
    else:
        report.warn(message)


def check_enrichment_backlog(report: Any, conn: Optional[sqlite3.Connection]) -> None:
    """Knowledge memories that have waited days for doc2query enrichment."""
    if conn is None:
        return
    try:
        from cairn.enrichment import ENRICH_ELIGIBLE_TYPES, MIN_CONTENT_CHARS

        placeholders = ",".join("?" * len(ENRICH_ELIGIBLE_TYPES))
        base = (
            f"FROM memories WHERE event_type IN ({placeholders}) AND length(content) >= ? "
            "AND (status IS NULL OR status = 'active')"
        )
        params = (*ENRICH_ELIGIBLE_TYPES, MIN_CONTENT_CHARS)
        enriched = conn.execute(
            f"SELECT COUNT(*) {base} AND metadata LIKE '%\"doc2query\"%'", params
        ).fetchone()[0]
        waiting = conn.execute(
            f"SELECT COUNT(*) {base} AND (metadata IS NULL OR metadata NOT LIKE '%\"doc2query\"%') "
            "AND created_at < ?",
            (*params, _iso_days_ago(ENRICHMENT_BACKLOG_AGE_DAYS)),
        ).fetchone()[0]
    except sqlite3.Error as e:
        report.warn(f"Enrichment backlog check failed: {e}")
        return
    if not enriched:
        report.ok("Enrichment: not in use (no enriched memories; needs an LLM provider)")
    elif waiting > ENRICHMENT_BACKLOG_WARN:
        report.warn(
            f"Enrichment backlog: {waiting} memories have waited more than "
            f"{ENRICHMENT_BACKLOG_AGE_DAYS} days ({enriched} enriched so far; the daily batch is "
            f"{ENRICHMENT_BACKLOG_WARN}) — is the LLM provider down or over quota?")
    else:
        report.ok(f"Enrichment current ({enriched} enriched, {waiting} waiting)")


def check_surfacing_scope(report: Any, conn: Optional[sqlite3.Connection]) -> None:
    """Does ambient surfacing show a session its own project's memories?"""
    if conn is None:
        return
    if not {"project", "surfaced_ids"} <= _table_columns(conn, "query_log"):
        report.ok("Surfacing scope: no data yet (query_log predates schema v18)")
        return
    try:
        from cairn.project_scope import resolve_project

        rows = conn.execute(
            "SELECT project, surfaced_ids FROM query_log WHERE ts >= ? AND project IS NOT NULL "
            "AND surfaced_ids IS NOT NULL",
            (_iso_days_ago(SURFACING_WINDOW_DAYS),),
        ).fetchall()
        packets = len(rows)
        shown: List[tuple] = []
        for project, raw_ids in rows:
            try:
                ids = json.loads(raw_ids) or []
            except ValueError:
                ids = []
            shown.extend((project, node_id) for node_id in ids)
        if not packets:
            report.ok("Surfacing scope: no project-scoped surfacing in the last "
                      f"{SURFACING_WINDOW_DAYS} days")
            return
        if len(shown) < SURFACING_MIN_SAMPLE:
            report.ok(f"Surfacing scope: {len(shown)} memories shown across {packets} packet(s) "
                      f"in {SURFACING_WINDOW_DAYS} days (too few to judge)")
            return
        wanted = sorted({node_id for _, node_id in shown})
        owners: Dict[str, str] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            for node_id, memory_project in conn.execute(
                f"SELECT node_id, project FROM memories WHERE node_id IN ({placeholders})", chunk
            ):
                owners[node_id] = resolve_project(memory_project)
        in_project = sum(1 for project, node_id in shown
                         if owners.get(node_id) and owners[node_id] == resolve_project(project))
        share = in_project / len(shown)
    except sqlite3.Error as e:
        report.warn(f"Surfacing scope check failed: {e}")
        return
    detail = (f"{in_project} of {len(shown)} memories shown in the last {SURFACING_WINDOW_DAYS} days "
              f"belong to the session's own project ({share:.0%}, {packets} packets)")
    if share < SURFACING_IN_PROJECT_MIN:
        report.warn(
            f"Surfacing scope: only {detail}. Sessions are mostly being shown unscoped or foreign "
            "memories — check that stored projects are slugs (config.json projects.paths) and that "
            "agents pass `project` to cairn_store.")
    else:
        report.ok(f"Surfacing scope healthy: {detail}")


def check_supersession_rate(report: Any, conn: Optional[sqlite3.Connection]) -> None:
    """Automatic supersession hiding an implausible share of new knowledge."""
    if conn is None:
        return
    try:
        cutoff = _iso_days_ago(SUPERSESSION_WINDOW_DAYS)
        stored = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE created_at >= ? AND event_type IN "
            "('decision', 'user_preference', 'user_fact', 'lesson_learned', 'error_pattern')",
            (cutoff,),
        ).fetchone()[0]
        # Current state, not the audit log: a supersession that was later
        # reverted (scripts/repair_supersessions.py) is no longer hiding anything.
        hidden = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE status = 'superseded' "
            "AND json_valid(metadata) AND json_extract(metadata, '$.superseded_at') >= ? "
            "AND COALESCE(json_extract(metadata, '$.superseded_by'), '') NOT LIKE 'manual%'",
            (cutoff,),
        ).fetchone()[0]
    except sqlite3.Error as e:
        report.warn(f"Supersession rate check failed: {e}")
        return
    if stored >= SUPERSESSION_MIN_STORES and hidden > SUPERSESSION_MAX_RATIO * stored:
        report.warn(
            f"Supersession rate high: {hidden} memories superseded for {stored} knowledge memories "
            f"stored in the last {SUPERSESSION_WINDOW_DAYS} days. A genuine update is rare; if the "
            "embedding model changed, re-measure SUPERSEDE_MIN_SIMILARITY "
            "(scripts/repair_supersessions.py restores wrongly hidden rows).")
    else:
        report.ok(f"Supersession rate normal ({hidden} superseded / {stored} knowledge memories "
                  f"stored in {SUPERSESSION_WINDOW_DAYS} days)")


def run_store_health(conn: Optional[sqlite3.Connection], report: Any = None) -> Any:
    """Run every check in this module against *conn*; returns the report."""
    report = report if report is not None else CollectingReport()
    report.section("Store Health")
    check_llm(report)
    check_enrichment_backlog(report, conn)
    check_surfacing_scope(report, conn)
    check_supersession_rate(report, conn)
    return report
