"""The probe-set judge: decision model when one is configured, text model otherwise.

One judge grades a whole probe set. A pair the decision model could not grade
is NOT handed to the text model: an answer key written by two graders with
different habits is worse than a slightly smaller one.
"""
import json

import pytest

import cairn.llm as llm
from cairn.evaluation import probe_set
from cairn.sqlite_store import SQLiteStore


@pytest.fixture(autouse=True)
def _env(tmp_cairn_dir, monkeypatch):
    for var in ("CAIRN_LLM_PROVIDER", "CAIRN_LLM_MODEL_DECISION", "CAIRN_LLM_MODEL_FAST"):
        monkeypatch.delenv(var, raising=False)
    llm.reset_health()
    yield


def _decision(grade, confidence=0.9):
    probabilities = {g: (confidence if g == grade else (1 - confidence) / 3) for g in range(4)}
    return llm.Decision(score=float(grade), grade=grade, confidence=confidence, probabilities=probabilities)


@pytest.fixture
def decision_judge(monkeypatch):
    monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("CAIRN_LLM_MODEL_DECISION", "gemini-decision-1")
    asked = []

    def decide(input_text, instructions, criteria, timeout=15.0):
        asked.append({"input": input_text, "instructions": instructions, "criteria": criteria})
        if "UNGRADABLE" in input_text:
            return None
        return _decision(3 if "retry policy" in input_text.split("Retrieved memory:")[1] else 0)

    monkeypatch.setattr(llm, "llm_decide", decide)
    return asked


@pytest.fixture
def text_judge(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "llm_complete", lambda prompt, system, **kw: calls.append(prompt) or "2")
    return calls


class TestJudgeGrade:
    def test_decision_model_grades_when_configured(self, decision_judge, text_judge):
        assert probe_set.judge_grade("how do retries work", "The retry policy is three attempts.") == 3
        assert text_judge == [], "the text judge must not run alongside the decision judge"
        (asked,) = decision_judge
        assert asked["input"] == "Query: how do retries work\n\nRetrieved memory:\nThe retry policy is three attempts."
        assert len(asked["criteria"]) == 4

    def test_text_model_grades_when_no_decision_model_is_set(self, text_judge):
        assert probe_set.judge_grade("q", "memory") == 2
        assert len(text_judge) == 1

    def test_ungraded_pair_is_not_passed_to_the_other_judge(self, decision_judge, text_judge):
        assert probe_set.judge_grade("q", "UNGRADABLE memory") is None
        assert text_judge == []

    def test_backend_is_reported(self, decision_judge, monkeypatch):
        assert probe_set.judge_backend() == {"backend": "decision", "model": "gemini-decision-1"}
        monkeypatch.delenv("CAIRN_LLM_MODEL_DECISION")
        monkeypatch.setenv("CAIRN_LLM_MODEL_FAST", "gemini-3.5-flash-lite")
        assert probe_set.judge_backend() == {"backend": "text", "model": "gemini-3.5-flash-lite"}


@pytest.fixture
def store(tmp_cairn_dir):
    s = SQLiteStore(db_path=tmp_cairn_dir / "snapshot.db")
    yield s
    s.close()


def _frozen_set(tmp_cairn_dir, store):
    relevant = store.store(content="The retry policy is three attempts with backoff.",
                           metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
    other = store.store(content="The deploy checklist disables the canary after the smoke run.",
                        metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
    lonely = store.store(content="The dashboard shows the queue depth per region.",
                         metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
    path = tmp_cairn_dir / "probes-v2-20260101-s1.json"
    probes = [
        {"query_text": "how many times do calls get retried", "method": "llm-divergent",
         "qrels": {relevant: 2, other: 2, "mem-000000000000": 3}, "meta": {"seed_memory_id": relevant}},
        {"query_text": "where is queue depth displayed", "method": "llm-divergent",
         "qrels": {lonely: 3}, "meta": {"seed_memory_id": lonely}},
    ]
    path.write_text(json.dumps({"version": 2, "seed": 1, "probe_count": 2, "probes": probes,
                                "content_sha256": "old", "skipped": []}))
    return path, relevant, other, lonely


class TestRejudge:
    def test_same_questions_new_answer_key(self, tmp_cairn_dir, store, decision_judge):
        path, relevant, other, lonely = _frozen_set(tmp_cairn_dir, store)
        payload = probe_set.rejudge_probe_set(store, str(path))

        assert payload["judge"] == {"backend": "decision", "model": "gemini-decision-1"}
        assert payload["rejudged_from"]["content_sha256"] == "old"
        assert payload["path"] != str(path), "the original set must be left in place"
        (kept,) = payload["probes"]
        assert kept["query_text"] == "how many times do calls get retried"
        assert kept["qrels"] == {relevant: 3, other: 0}, "missing memories drop out; grades are the new judge's"
        assert kept["meta"]["judge_confidence"][relevant] == pytest.approx(0.9)
        assert payload["skipped"] == [{"id": lonely, "reason": "no_relevant_in_pool"}]
        on_disk = json.loads(open(payload["path"]).read())
        assert on_disk["probe_count"] == 1 and on_disk["content_sha256"] == payload["content_sha256"] != "old"
        assert json.loads(path.read_text())["content_sha256"] == "old"

    def test_a_probe_with_an_ungradable_pair_is_dropped_whole(self, tmp_cairn_dir, store, decision_judge):
        path, relevant, other, _ = _frozen_set(tmp_cairn_dir, store)
        with store._lock:
            store._conn.execute("UPDATE memories SET content = 'UNGRADABLE now' WHERE node_id = ?", (other,))
            store._commit()
        payload = probe_set.rejudge_probe_set(store, str(path))
        assert payload["probes"] == []
        assert {"id": relevant, "reason": "judge_failed"} in payload["skipped"]

    def test_build_records_which_judge_wrote_the_key(self, store, decision_judge, monkeypatch, tmp_cairn_dir):
        seed_id = store.store(content="The retry policy is three attempts with backoff.",
                              metadata={"event_type": "decision", "project": "p"}, skip_inference=True)
        from cairn.evaluation import retrieval_eval
        monkeypatch.setattr(retrieval_eval, "sample_memories", lambda store, sample_size, seed: [
            {"id": seed_id, "content": "The retry policy is three attempts with backoff.", "event_type": "decision"}])
        monkeypatch.setattr(probe_set, "generate_divergent_query", lambda content: ("how often are calls repeated", 0.0))
        monkeypatch.setattr(probe_set, "_pool_candidates", lambda *a, **k: [seed_id])
        payload = probe_set.build_probe_set(store, size=1, seed=7, out_path=str(tmp_cairn_dir / "out.json"))
        assert payload["judge"] == {"backend": "decision", "model": "gemini-decision-1"}
        assert payload["probes"][0]["qrels"] == {seed_id: 3}
        assert payload["probes"][0]["meta"]["judge_confidence"] == {seed_id: 0.9}
