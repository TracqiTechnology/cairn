"""Ranking when the cross-encoder gives no scores.

The daemon leaves reranking out while the machine is overloaded, and an install
may lack the model. Results then kept their fused channel order, which favours
shared words over meaning: MRR 0.64 on the frozen probes, against 0.76 for the
query cosine the reranking step already has.
"""
import math

import pytest

from cairn.sqlite_store import EMBEDDING_DIM

QUERY = "how many times may the suite run on CI"


def _unit(seed):
    raw = [math.sin(seed * (i + 1)) for i in range(EMBEDDING_DIM)]
    norm = math.sqrt(sum(x * x for x in raw))
    return [x / norm for x in raw]


def _at_cosine(base, cosine, seed):
    other = _unit(seed)
    dot = sum(b * o for b, o in zip(base, other))
    ortho = [o - dot * b for b, o in zip(base, other)]
    norm = math.sqrt(sum(x * x for x in ortho))
    sin = math.sqrt(1.0 - cosine * cosine)
    return [cosine * b + sin * o / norm for b, o in zip(base, ortho)]


@pytest.fixture
def ranked(store, monkeypatch):
    """The answer in other words, and an off-topic note that repeats the query's
    words. Returns (answer id, note id, a function that runs the query)."""
    monkeypatch.setenv("CAIRN_CROSS_ENCODER", "0")
    asked = _unit(1.0)
    monkeypatch.setattr("cairn.embedding.generate_embedding", lambda *a, **k: asked)
    monkeypatch.setattr("cairn.embedding.is_embedding_degraded", lambda: False)

    def add(content, cosine, seed):
        return store.store(content=content, embedding=_at_cosine(asked, cosine, seed),
                           metadata={"event_type": "decision"}, skip_inference=True)

    answer = add("Ruling: one change gets one full test pass, on its pull request.", 0.85, 5.0)
    note = add("How many times the CI suite may run times out: the CI suite run on many hosts.", 0.60, 9.0)
    return answer, note, lambda: [r.id for r in store.query(QUERY, limit=5, use_cache=False)]


def test_similarity_decides_when_there_are_no_reranker_scores(ranked):
    answer, note, ask = ranked
    assert ask()[:2] == [answer, note]


def test_hash_vectors_do_not_decide(ranked, monkeypatch):
    """Without the embedding model a cosine is noise; the word match has to do."""
    answer, note, ask = ranked
    monkeypatch.setattr("cairn.embedding.is_embedding_degraded", lambda: True)
    assert ask()[0] == note
