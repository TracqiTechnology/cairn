"""Decision models: typed questions answered with a probability per option.

A text model asked to "respond with a single digit" can change its answer
between identical calls and gives no signal for how sure it is. A decision
model returns the same distribution every time. Cairn uses one (when
configured) to grade probe sets; nothing else calls it.
"""
import io
import json
import logging
import urllib.error

import pytest

import cairn.llm as llm

SECRET = "AQ.decision-test-key-0000000000000000000000"
BANDS = ["Not relevant", "Tangential", "Relevant", "Highly relevant"]


@pytest.fixture(autouse=True)
def _fresh(tmp_cairn_dir, monkeypatch):
    for var in ("CAIRN_LLM_PROVIDER", "CAIRN_LLM_MODEL_DECISION", "CAIRN_LLM_DECISIONS_URL",
                "CAIRN_LLM_API_KEY", "CAIRN_LLM_MAX_RPM"):
        monkeypatch.delenv(var, raising=False)
    llm.reset_health()
    yield
    llm.reset_health()


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", SECRET)
    monkeypatch.setenv("CAIRN_LLM_MODEL_DECISION", "gemini-decision-1")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _answer(probabilities, score=None):
    best = max(probabilities, key=probabilities.get)
    return {"answers": {"q": {
        "type": "score", "probabilities": probabilities, "confidence": probabilities[best],
        "score": score if score is not None else sum(int(k) * v for k, v in probabilities.items()),
    }}, "usage": {"total_input_tokens": 297}}


@pytest.fixture
def api(monkeypatch):
    """Fake the HTTP layer; records each request, replies with the queued payloads."""
    calls, replies = [], []

    def urlopen(request, timeout=None):
        calls.append({"url": request.full_url, "headers": dict(request.header_items()),
                      "body": json.loads(request.data.decode()), "timeout": timeout})
        reply = replies.pop(0) if replies else _answer({"0": 0.1, "1": 0.2, "2": 0.3, "3": 0.4})
        if isinstance(reply, Exception):
            raise reply
        return _Response(json.dumps(reply).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return calls, replies


class TestConfiguration:
    def test_off_unless_a_decision_model_is_named(self, monkeypatch, api):
        monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
        monkeypatch.setenv("GOOGLE_API_KEY", SECRET)
        assert llm.decision_model() == ""
        assert llm.llm_decide("input", "question", BANDS) is None
        assert api[0] == []

    def test_model_can_come_from_config_json(self, monkeypatch, tmp_cairn_dir):
        (tmp_cairn_dir / "config.json").write_text(json.dumps({"llm": {"decision_model": "gemini-decision-1"}}))
        assert llm.decision_model() == "gemini-decision-1"

    def test_empty_env_var_switches_it_off_over_config(self, monkeypatch, tmp_cairn_dir):
        """The provider benchmark must be able to force the text judge."""
        (tmp_cairn_dir / "config.json").write_text(json.dumps({"llm": {"decision_model": "gemini-decision-1"}}))
        monkeypatch.setenv("CAIRN_LLM_MODEL_DECISION", "")
        assert llm.decision_model() == ""

    def test_provider_without_a_decisions_endpoint_declines(self, monkeypatch, api):
        monkeypatch.setenv("CAIRN_LLM_PROVIDER", "groq")
        monkeypatch.setenv("GROQ_API_KEY", SECRET)
        monkeypatch.setenv("CAIRN_LLM_MODEL_DECISION", "some-decision-model")
        assert llm.llm_decide("input", "question", BANDS) is None
        assert api[0] == []

    def test_keyless_install_stays_silent(self, monkeypatch, api, caplog):
        monkeypatch.setenv("CAIRN_LLM_PROVIDER", "gemini")
        monkeypatch.setenv("CAIRN_LLM_MODEL_DECISION", "gemini-decision-1")
        with caplog.at_level(logging.DEBUG, logger="cairn.llm"):
            assert llm.llm_decide("input", "question", BANDS) is None
        assert api[0] == [] and not [r for r in caplog.records if r.levelno >= logging.WARNING]


class TestRequest:
    def test_sends_one_scored_question_about_the_input(self, gemini, api):
        calls, _ = api
        llm.llm_decide("Query: q\n\nRetrieved memory:\nm", "Rate the relevance.", BANDS, timeout=7.0)
        (call,) = calls
        assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/decisions"
        assert call["headers"]["X-goog-api-key"] == SECRET
        assert call["timeout"] == 7.0
        assert call["body"] == {
            "model": "models/gemini-decision-1",
            "input": "Query: q\n\nRetrieved memory:\nm",
            "questions": {"q": {"type": "score", "instructions": "Rate the relevance.", "criteria": BANDS}},
        }

    def test_endpoint_override(self, gemini, api, monkeypatch):
        monkeypatch.setenv("CAIRN_LLM_DECISIONS_URL", "http://localhost:9/decisions")
        llm.llm_decide("i", "q", BANDS)
        assert api[0][0]["url"] == "http://localhost:9/decisions"


class TestAnswer:
    def test_grade_is_the_most_probable_option(self, gemini, api):
        api[1].append(_answer({"0": 0.02, "1": 0.08, "2": 0.65, "3": 0.25}))
        decision = llm.llm_decide("i", "q", BANDS)
        assert decision.grade == 2
        assert decision.confidence == pytest.approx(0.65)
        assert decision.probabilities == {0: 0.02, 1: 0.08, 2: 0.65, 3: 0.25}
        assert decision.score == pytest.approx(0.08 + 1.3 + 0.75)

    def test_success_is_recorded_in_health_and_usage(self, gemini, api):
        llm.reset_usage()
        llm.llm_decide("i", "q", BANDS)
        assert llm.get_health()["status"] == "ok"
        assert llm.get_last_usage()["input_tokens"] == 297


class TestFailure:
    def test_http_error_is_loud_and_returns_none(self, gemini, api, caplog):
        api[1].append(urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(
            json.dumps({"error": {"message": f"model not found for key {SECRET}"}}).encode())))
        with caplog.at_level(logging.WARNING, logger="cairn.llm"):
            assert llm.llm_decide("i", "q", BANDS) is None
        warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 1 and "404" in warnings[0] and "gemini-decision-1" in warnings[0]
        assert SECRET not in caplog.text
        assert llm.get_health()["status"] == "failing"

    def test_malformed_answer_is_a_failure_not_a_guess(self, gemini, api):
        api[1].append({"answers": {"q": {"type": "score"}}})
        assert llm.llm_decide("i", "q", BANDS) is None
        assert llm.get_health()["consecutive_failures"] == 1

    def test_network_error_returns_none(self, gemini, api):
        api[1].append(urllib.error.URLError("timed out"))
        assert llm.llm_decide("i", "q", BANDS) is None
