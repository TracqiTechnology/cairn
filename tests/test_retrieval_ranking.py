"""Query ranking: the memory that answers the query comes first, and every
result carries an absolute match score.

The fused score (RRF over vector, text and entity channels, multiplied by
type, decay, feedback and word-overlap factors) ranked lexical pile-ons above
the memory that answered the query: on the judged probe set its AUC between
relevant and irrelevant results was 0.62, against 0.86 for the raw cosine and
0.83 for the cross-encoder. And because ``relevance`` is normalized to the top
result, the hooks' relevance floor could never reject a weak best match, so
prompt surfacing always injected something.
"""
import math

import pytest

from cairn.sqlite_store import EMBEDDING_DIM

QUERY = "why do dev api requests hang before returning a 503"
# Repeats the query's words without answering it.
PILE_ON = ("Decision: log every dev api request that returns a 503 or hangs, "
           "with the route and the request id, so we can see why.")
# Answers it in other words.
ANSWER = ("Force-Server's nightly load test stops the staging stack for ~35 min; "
          "calls in that window time out behind Caddy.")


def _unit(cos: float, axis: int) -> list:
    """A unit vector with cosine *cos* to the query vector (axis 0)."""
    v = [0.0] * EMBEDDING_DIM
    v[0] = cos
    v[axis] = math.sqrt(1.0 - cos * cos)
    return v


Q_VEC = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


@pytest.fixture
def ce_logits(monkeypatch):
    """Cross-encoder stub: a logit per memory, keyed by a content prefix.
    The logits are close, as they often are on real queries, so the old
    'override rank 1 only when the CE is confident' rule never fired."""
    table = {}

    def fake(query, passages, temporal_metadata=None):
        out = []
        for p in passages:
            out.append(next((v for k, v in table.items() if p.startswith(k)), -9.0))
        return out

    import cairn.reranker
    monkeypatch.setattr(cairn.reranker, "cross_encoder_score", fake)
    return table


def _store(db, content, cos, axis, event_type):
    return db.store(content=content, metadata={"event_type": event_type},
                    embedding=_unit(cos, axis), skip_inference=True)


def test_the_answer_outranks_a_lexical_pile_on(store, ce_logits):
    if not store._vec_available:
        pytest.skip("sqlite-vec unavailable")
    pile = _store(store, PILE_ON, 0.55, 1, "decision")
    answer = _store(store, ANSWER, 0.80, 2, "lesson_learned")
    ce_logits[PILE_ON[:20]] = -1.5
    ce_logits[ANSWER[:20]] = -1.0

    results = store.query(QUERY, limit=5, query_embedding=Q_VEC, use_cache=False)
    ids = [r.id for r in results]
    assert ids[0] == answer, ids
    assert pile in ids


def test_results_carry_an_absolute_match_score(store, ce_logits):
    """relevance is 1.0 for whatever comes first; match says how good it is."""
    if not store._vec_available:
        pytest.skip("sqlite-vec unavailable")
    _store(store, ANSWER, 0.52, 2, "lesson_learned")
    ce_logits[ANSWER[:20]] = -8.0

    [weak] = store.query(QUERY, limit=5, query_embedding=Q_VEC, use_cache=False)
    assert weak.relevance == pytest.approx(1.0)
    assert weak.match == pytest.approx(0.52 - 0.08, abs=1e-3)


def test_strong_keyword_hits_are_still_reranked(store, ce_logits, monkeypatch):
    """A sharp keyword hit skips fusion; the candidates it brings back still
    need ordering by how well they answer the query."""
    if not store._vec_available:
        pytest.skip("sqlite-vec unavailable")
    import cairn.sqlite_store._query as Q
    monkeypatch.setattr(Q, "STRONG_SIGNAL_THRESHOLD", 0.0)
    monkeypatch.setattr(Q, "STRONG_SIGNAL_GAP", 0.0)
    # Shares only "requests" and "503" with the query; the pile-on shares more.
    answer_text = "Requests time out during the nightly load test; Caddy then answers 503."
    pile = _store(store, PILE_ON, 0.55, 1, "decision")
    answer = _store(store, answer_text, 0.80, 2, "lesson_learned")
    ce_logits[PILE_ON[:20]] = -1.5
    ce_logits[answer_text[:20]] = -1.0

    calls = []
    orig = Q.QueryMixin._query_phase_fusion
    monkeypatch.setattr(Q.QueryMixin, "_query_phase_fusion",
                        lambda self, ctx: calls.append(1) or orig(self, ctx))
    results = store.query(QUERY, limit=5, query_embedding=Q_VEC, use_cache=False)
    assert calls == [], "the strong-signal shortcut did not run"
    assert [r.id for r in results][:2] == [answer, pile]


@pytest.fixture
def hook_store(tmp_cairn_dir, monkeypatch, ce_logits):
    """The bridge store the hooks query, with the prompt embedding pinned."""
    from cairn.bridge import _get_store, reset_memory
    import cairn.embedding
    reset_memory()
    monkeypatch.setattr(cairn.embedding, "generate_embedding", lambda text, *a, **k: list(Q_VEC))
    db = _get_store()
    if not db._vec_available:
        pytest.skip("sqlite-vec unavailable")
    yield db
    reset_memory()


def _prompt(text):
    from cairn.server import hook_server as H
    H._last_prompt.clear()
    return H._do_surface_prompt({"prompt": text, "session_id": "s-rank"})


def test_prompt_hook_stays_silent_when_nothing_matches_well(hook_store, ce_logits):
    """Before: the top result always had relevance 1.0, cleared the 0.30
    floor, and was injected however unrelated it was."""
    unrelated = "Owner decision: the settings screen gets a gear icon in the dashboard header."
    _store(hook_store, unrelated, 0.51, 3, "decision")
    ce_logits[unrelated[:20]] = -10.0
    assert _prompt(QUERY) == ""


def test_prompt_hook_shows_the_best_match_first(hook_store, ce_logits):
    """Before: the packet re-weighted by type (decision 2.4 > lesson 1.8) and
    rendered decisions before lessons, so under the block budget the better
    match was the one cut."""
    from cairn.server import hook_server as H
    _store(hook_store, PILE_ON, 0.62, 1, "decision")
    _store(hook_store, ANSWER, 0.80, 2, "lesson_learned")
    ce_logits[PILE_ON[:20]] = -1.5
    ce_logits[ANSWER[:20]] = -1.0

    block = _prompt(QUERY)
    assert "nightly load test" in block
    if "log every dev api request" in block:
        assert block.index("nightly load test") < block.index("log every dev api request")
    assert len(block) <= H._DEFAULTS["max_block_chars"]
