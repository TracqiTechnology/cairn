"""Two decision points where a hook acts instead of waiting for the agent to ask.

Plan surfacing: when the agent leaves plan mode, the plan is the richest
description of the work there will be, so it is the query.

Lessons prompt: the store fills with records of what a session did, and the
durable rule rarely makes it into the repo. Once per substantial session, the
Stop hook asks the agent to propose (not apply) up to three short edits to the
repo's CLAUDE.md, docs or LESSONS.md.
"""
import json

import pytest

from cairn.server import hook_server as H
from tests.test_retrieval_ranking import _unit  # noqa: F401  (fixtures below)
from tests.test_retrieval_ranking import ce_logits, hook_store  # noqa: F401

PLAN = ("Plan: wire the tuner hub's tune requests to Force-Server. 1. Add the API client. "
        "2. Replace sample data in the hub. 3. Record payments from the tuner side.")
CONTRACT = ("Force-Server tune requests contract: POST /tune-requests; tuner side /tuner/requests; "
            "money is priceMinor/paidMinor/amountDue; there is no QUOTED status.")


def _data(name):
    from cairn.cli import DATA_DIR
    return json.loads((DATA_DIR / name).read_text())


def test_leaving_plan_mode_surfaces_memories_for_the_plan(hook_store, ce_logits):
    hook_store.store(content=CONTRACT, metadata={"event_type": "decision", "project": "force-server"},
                     embedding=_unit(0.82, 2), skip_inference=True)
    ce_logits[CONTRACT[:20]] = 1.0
    block = H._do_surface_plan({"tool_name": "ExitPlanMode", "tool_input": json.dumps({"plan": PLAN}),
                                "session_id": "s-plan", "cwd": "/Users/k/Projects/tracqi-web"})
    assert "priceMinor" in block


def test_a_plan_with_nothing_relevant_surfaces_nothing(hook_store, ce_logits):
    hook_store.store(content=CONTRACT, metadata={"event_type": "decision", "project": "force-server"},
                     embedding=_unit(0.30, 2), skip_inference=True)
    block = H._do_surface_plan({"tool_name": "ExitPlanMode", "tool_input": json.dumps({"plan": PLAN}),
                                "session_id": "s-plan2", "cwd": "/Users/k/Projects/tracqi-web"})
    assert block == ""


def test_setup_wires_plan_surfacing_and_the_lessons_prompt():
    manifest = _data("hooks-core.json")
    post = [(h["matcher"], h["script"]) for h in manifest["PostToolUse"]]
    assert ("ExitPlanMode", "fast_hook.py surface_plan") in post
    assert {"script": "fast_hook.py lessons_prompt", "timeout": 5000, "matcher": ""} in manifest["Stop"]
    assert H._SURFACE_WORKERS["surface_plan"] == "_do_surface_plan"


def test_the_lessons_decision_is_returned_by_the_daemon_not_deferred(tmp_path, lessons):
    import asyncio
    payload = {"session_id": "s9", "transcript_path": _transcript(tmp_path, 6)}
    out = asyncio.run(H._dispatch("lessons_prompt", payload))
    assert json.loads(out["output"])["decision"] == "block"


# --- lessons prompt -------------------------------------------------------

def _transcript(tmp_path, edits):
    lines = []
    for i in range(edits):
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": f"/r/src/f{i}.ts"}}]}})
    lines.append({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}})
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines))
    return str(p)


@pytest.fixture
def lessons(monkeypatch):
    H._lessons_prompted.clear()
    monkeypatch.setattr(H, "_cfg", lambda: dict(H._DEFAULTS))
    monkeypatch.setattr(H, "_capture_cfg", lambda: {})
    return H


def test_a_substantial_session_is_asked_for_lessons_once(tmp_path, lessons):
    payload = {"session_id": "s1", "transcript_path": _transcript(tmp_path, 6), "stop_hook_active": False}
    out = json.loads(lessons._do_lessons_prompt(payload))
    assert out["decision"] == "block"
    assert "cairn-lessons" in out["reason"]
    assert "propose" in out["reason"].lower()
    # Once per session, and never while the agent is already answering a Stop hook.
    assert lessons._do_lessons_prompt(payload) == ""
    assert lessons._do_lessons_prompt({**payload, "session_id": "s2", "stop_hook_active": True}) == ""


def test_a_short_session_is_not_asked(tmp_path, lessons):
    payload = {"session_id": "s3", "transcript_path": _transcript(tmp_path, 2)}
    assert lessons._do_lessons_prompt(payload) == ""


def test_the_lessons_prompt_can_be_turned_off(tmp_path, lessons, monkeypatch):
    monkeypatch.setattr(H, "_capture_cfg", lambda: {"lessons_prompt": False})
    payload = {"session_id": "s4", "transcript_path": _transcript(tmp_path, 9)}
    assert lessons._do_lessons_prompt(payload) == ""


def test_the_lessons_skill_ships_with_cairn():
    from cairn.cli import DATA_DIR
    skill = (DATA_DIR / "skills" / "cairn-lessons" / "SKILL.md").read_text()
    assert skill.startswith("---\nname: cairn-lessons\n")
    for must in ("CLAUDE.md", "docs/", "LESSONS.md", "git log", "approve"):
        assert must in skill


def test_setup_installs_the_lessons_skill(tmp_path, monkeypatch):
    from cairn import cli
    monkeypatch.setattr(cli.Path, "home", classmethod(lambda cls: tmp_path))
    cli._install_skills()
    assert (tmp_path / ".claude" / "skills" / "cairn-lessons" / "SKILL.md").exists()
