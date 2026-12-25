"""The embedder and the reranker are shared by every session of the daemon.

Its queries run side by side, so the models must load once however many callers
arrive first, and one slow rerank must not make a caller wait past its limit.
"""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from cairn import embedding, reranker

WAIT_S = 10


def _together(n, fn):
    """Call *fn* from *n* threads at once and return the results."""
    start, results = threading.Barrier(n), [None] * n

    def run(i):
        start.wait(WAIT_S)
        results[i] = fn()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT_S * 2)
    return results


@pytest.fixture
def slow_onnx(monkeypatch, tmp_path):
    """An onnxruntime whose sessions take a moment to load; yields the options of each load."""
    import onnxruntime
    import tokenizers

    loads = []

    def load(path, sess_options, **_):
        loads.append(sess_options)
        time.sleep(0.2)
        return SimpleNamespace(path=path)

    tokenizer = SimpleNamespace(enable_padding=lambda **_: None, enable_truncation=lambda **_: None)
    monkeypatch.setattr(onnxruntime, "InferenceSession", load)
    monkeypatch.setattr(tokenizers, "Tokenizer", SimpleNamespace(from_file=lambda _: tokenizer))
    (tmp_path / "model.onnx").touch()
    return loads


def _spins(options):
    """Whether ONNX threads busy-wait between tasks, stealing CPU from parallel queries."""
    return options.get_session_config_entry("session.intra_op.allow_spinning") != "0"


def test_concurrent_first_queries_load_one_embedder(slow_onnx, monkeypatch, tmp_path):
    monkeypatch.delenv("CAIRN_SKIP_EMBEDDINGS", raising=False)
    monkeypatch.setattr(embedding, "_get_onnx_model_dir", lambda: str(tmp_path))
    monkeypatch.setattr(embedding, "_ONNX_DEFAULT_DIR", str(tmp_path))
    embedding.reset_embedding_state()

    models = _together(6, embedding._get_embedding_model)

    assert None not in models
    assert len(slow_onnx) == 1
    assert _spins(slow_onnx[0]) is False


def test_concurrent_first_queries_load_one_reranker(slow_onnx, monkeypatch, tmp_path):
    monkeypatch.delenv("CAIRN_CROSS_ENCODER", raising=False)
    monkeypatch.setattr(reranker, "_RERANKER_DEFAULT_DIR", str(tmp_path))
    reranker.reset_reranker_state()
    try:
        models = _together(6, reranker._get_reranker_model)
    finally:
        reranker.reset_reranker_state()

    assert None not in models
    assert len(slow_onnx) == 1
    assert _spins(slow_onnx[0]) is False


def test_one_sessions_fallback_is_not_reported_to_another(monkeypatch):
    """store() tags or discards a hash vector when is_embedding_degraded() says
    so. Another thread's healthy query must not talk it out of that."""
    monkeypatch.setattr(embedding, "_has_embedding_backend", lambda: False)
    embedding.generate_embedding("a memory the model could not embed")

    threading.Thread(target=embedding._set_degraded, args=(False,)).start()
    time.sleep(0.05)

    assert embedding.is_embedding_degraded() is True


class _Session:
    """Stands in for the ONNX session; *run* decides how a call behaves."""

    def __init__(self, run):
        self._run = run

    def get_inputs(self):
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def run(self, _outputs, feed, options=None):
        return self._run(feed, options)


def _scores(feed):
    return [np.arange(len(feed["input_ids"]), dtype=np.float32).reshape(-1, 1)]


def _stuck_until_told_to_stop(feed, options):
    give_up = time.perf_counter() + WAIT_S
    while time.perf_counter() < give_up:
        if options is not None and options.terminate:
            raise RuntimeError("Exiting due to terminate flag being set to true.")
        time.sleep(0.005)
    return _scores(feed)


@pytest.fixture
def model(monkeypatch):
    """Install a fake reranker model: ``model(run)``."""
    monkeypatch.setattr(reranker, "_paused_until", 0.0)
    monkeypatch.delenv("CAIRN_CROSS_ENCODER", raising=False)
    encoding = SimpleNamespace(ids=[1], attention_mask=[1], type_ids=[0])
    tokenizer = SimpleNamespace(encode_batch=lambda pairs: [encoding] * len(pairs))
    return lambda run: monkeypatch.setattr(reranker, "_RERANKER_MODEL", (tokenizer, _Session(run)))


def test_a_rerank_that_runs_out_of_time_is_dropped(model, monkeypatch):
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "50")
    model(_stuck_until_told_to_stop)

    assert reranker.cross_encoder_score("q", ["a", "b"]) is None


def test_a_caller_does_not_wait_past_its_limit_for_another_rerank(model, monkeypatch):
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "50")
    release, inside = threading.Event(), threading.Event()

    def hold(feed, options):  # ignores the stop flag, like a long ONNX node
        inside.set()
        release.wait(WAIT_S)
        return _scores(feed)

    model(hold)
    first = threading.Thread(target=reranker.cross_encoder_score, args=("q", ["a"]))
    first.start()
    try:
        assert inside.wait(WAIT_S)
        assert reranker.cross_encoder_score("q", ["a"]) is None
        assert first.is_alive()
    finally:
        release.set()
        first.join(WAIT_S)


def test_after_running_out_of_time_reranking_pauses(model, monkeypatch):
    """On an overloaded machine the next rerank would run out of time as well;
    trying it would add the whole limit to every query and use none of it."""
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "50")
    now = [1000.0]
    monkeypatch.setattr(reranker._time_module, "monotonic", lambda: now[0])
    model(_stuck_until_told_to_stop)
    reranker.cross_encoder_score("q", ["a"])

    runs = []
    model(lambda feed, options: runs.append(1) or _scores(feed))
    now[0] += reranker._PAUSE_S - 1
    assert reranker.cross_encoder_score("q", ["a"]) is None
    assert runs == []

    now[0] += 2
    assert reranker.cross_encoder_score("q", ["a"]) == [0.0]


def test_a_rerank_that_started_late_does_not_pause_the_others(model, monkeypatch):
    """Waiting for its turn used up its time. That says nothing about the machine."""
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "1000")
    first_inside, release = threading.Event(), threading.Event()

    def run(feed, options):
        if first_inside.is_set():
            return _stuck_until_told_to_stop(feed, options)
        first_inside.set()
        release.wait(WAIT_S)
        return _scores(feed)

    model(run)
    first = threading.Thread(target=reranker.cross_encoder_score, args=("q", ["a"]))
    second = threading.Thread(target=reranker.cross_encoder_score, args=("q", ["a"]))
    first.start()
    assert first_inside.wait(WAIT_S)
    second.start()
    time.sleep(0.7)
    release.set()
    first.join(WAIT_S)
    second.join(WAIT_S)

    model(lambda feed, options: _scores(feed))
    assert reranker.cross_encoder_score("q", ["a"]) == [0.0]


def test_slow_preparation_does_not_keep_reranking_from_pausing(model, monkeypatch):
    """A busy machine is slow before the model runs, too."""
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "1000")
    model(_stuck_until_told_to_stop)
    get_model = reranker._get_reranker_model

    def slowly(timeout):
        time.sleep(0.3)
        return get_model(timeout)

    monkeypatch.setattr(reranker, "_get_reranker_model", slowly)
    assert reranker.cross_encoder_score("q", ["a"]) is None

    model(lambda feed, options: _scores(feed))
    assert reranker.cross_encoder_score("q", ["a"]) is None


def test_a_caller_with_less_time_does_not_pause_the_others(model, monkeypatch):
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "10000")
    model(_stuck_until_told_to_stop)
    with reranker.time_limit(0.05):
        assert reranker.cross_encoder_score("q", ["a"]) is None

    model(lambda feed, options: _scores(feed))
    assert reranker.cross_encoder_score("q", ["a"]) == [0.0]


def test_a_rerank_within_its_limit_is_used(model, monkeypatch):
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "10000")
    model(lambda feed, options: _scores(feed))

    assert reranker.cross_encoder_score("q", ["a", "b", "c"]) == [0.0, 1.0, 2.0]


def test_evaluation_ignores_the_limit(model, monkeypatch):
    """The weekly score must not drop because the machine was busy."""
    monkeypatch.setenv("CAIRN_CE_BUDGET_MS", "1")

    def slow(feed, options):
        time.sleep(0.1)
        if options is not None and options.terminate:
            raise RuntimeError("terminated")
        return _scores(feed)

    model(slow)
    assert reranker.cross_encoder_score("q", ["a"]) is None
    with reranker.time_limit(None):
        assert reranker.cross_encoder_score("q", ["a"]) == [0.0]
