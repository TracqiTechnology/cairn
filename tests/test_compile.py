"""`cairn compile`: a project's durable memories as an always-loaded rules file.

Retrieval fails both ways: an agent rarely asks for memory, and pushed
memory has to be precise. A small file that CLAUDE.md imports is loaded into
every session with nothing to retrieve, and the regenerated file is a diff in
the repo for the user to review.
"""
import json
from types import SimpleNamespace

import pytest

from cairn import compile_rules as C


def _put(db, content, event_type, project="billfold-web", **meta):
    return db.store(content=content, metadata={"event_type": event_type, "project": project, **meta},
                    skip_inference=True)


@pytest.fixture
def seeded(store):
    ids = {
        "pref": _put(store, "Owner rule: relevance is shown only as a score (NN/100); High/Medium/Low name the lobbyist's priority.", "user_preference"),
        "gotcha": _put(store, "Live tier: GET /api/clients returns active clients only; pass includeArchived=true for the Archived tab.", "error_pattern"),
        "lesson": _put(store, "Never mock the session in route tests; the middleware reads the cookie directly.", "lesson_learned"),
        "narrative_decision": _put(store, "billfold-web PR #417 shipped: Settings invite email is per-row, merged 2026-09-29.", "decision"),
        "task": _put(store, "Coroner RCA completed for bfw12v3-auto.", "task_completion"),
        "other_project": _put(store, "Never call runBlocking in TimingService.", "lesson_learned", project="obd2-android"),
        "archived": _put(store, "Never use the v1 alerts endpoint.", "constraint"),
        "agent_note": _put(store, "[gemini-agent:knowledge-gap-hunter] Never ship the v1 picker.", "lesson_learned", tags=["gemini-agent"]),
        "quote": _put(store, "Answered from source after the user's words: \"look at the code\".", "lesson_learned"),
    }
    store._conn.execute("UPDATE memories SET status = 'archived' WHERE node_id = ?", (ids["archived"],))
    store._conn.commit()
    return store, ids


def test_selects_this_projects_durable_rules(seeded):
    store, ids = seeded
    chosen = [r["id"] for r in C.select_rules(store, "billfold-web")]
    assert set(chosen) >= {ids["pref"], ids["gotcha"], ids["lesson"]}
    assert ids["task"] not in chosen
    assert ids["other_project"] not in chosen
    assert ids["archived"] not in chosen
    # A record of what shipped is not a rule; a verbatim quote stays out of the repo.
    assert ids["narrative_decision"] not in chosen
    assert ids["quote"] not in chosen
    assert ids["agent_note"] not in chosen


def test_rendering_fits_the_budget_and_names_each_memory(seeded):
    store, ids = seeded
    text = C.render("billfold-web", C.select_rules(store, "billfold-web", max_chars=400))
    assert len(text) <= 400 + 400  # header + at most max_chars of rules
    assert ids["pref"][:12] in text
    assert "cairn compile" in text


def test_excluded_ids_are_left_out(seeded):
    store, ids = seeded
    chosen = [r["id"] for r in C.select_rules(store, "billfold-web", exclude={ids["gotcha"][:12]})]
    assert ids["gotcha"] not in chosen


def test_write_adds_the_rules_file_and_one_import(tmp_path):
    repo = tmp_path / "billfold-web"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("# billfold-web\n\nUse pnpm.\n")
    assert C.write_rules(str(repo), "# rules v1\n") == "created"
    assert (repo / ".claude" / "cairn-rules.md").read_text() == "# rules v1\n"
    md = (repo / "CLAUDE.md").read_text()
    assert md.startswith("# billfold-web\n\nUse pnpm.\n")
    assert md.count("@.claude/cairn-rules.md") == 1
    assert C.write_rules(str(repo), "# rules v1\n") == "unchanged"
    assert C.write_rules(str(repo), "# rules v2\n") == "updated"
    assert (repo / "CLAUDE.md").read_text().count("@.claude/cairn-rules.md") == 1


@pytest.mark.usefixtures("_reset_bridge")
def test_cli_compile_is_a_dry_run_without_write(tmp_path, capsys):
    from cairn.bridge import _get_store
    from cairn.cli import cmd_compile
    repo = tmp_path / "billfold-web"
    repo.mkdir()
    _put(_get_store(), "Never mock the session in route tests; the middleware reads the cookie directly.", "lesson_learned")
    cmd_compile(SimpleNamespace(repo=str(repo), project="billfold-web", write=False, max_chars=6000))
    assert "Never mock the session" in capsys.readouterr().out
    assert not (repo / ".claude" / "cairn-rules.md").exists()
    cmd_compile(SimpleNamespace(repo=str(repo), project="billfold-web", write=True, max_chars=6000))
    assert "Never mock the session" in (repo / ".claude" / "cairn-rules.md").read_text()


@pytest.mark.usefixtures("_reset_bridge")
def test_the_nightly_job_compiles_only_configured_repos(tmp_path, tmp_cairn_dir):
    from cairn import scheduler
    from cairn.bridge import _get_store
    repo = tmp_path / "billfold-web"
    repo.mkdir()
    _put(_get_store(), "Never mock the session in route tests; the middleware reads the cookie directly.", "lesson_learned")
    scheduler._job_compile()
    assert not (repo / ".claude" / "cairn-rules.md").exists()
    (tmp_cairn_dir / "config.json").write_text(json.dumps(
        {"compile": {"repos": {str(repo): "billfold-web"}}}))
    scheduler._job_compile()
    assert "Never mock the session" in (repo / ".claude" / "cairn-rules.md").read_text()
    assert any(j.name == "compile" for j in scheduler.JOBS)
