"""Contradiction heuristics are for short statements, not engineering notes.

``detect_contradictions`` looks for negations ("not", "never"), antonym pairs
("on"/"off", "add"/"remove", "before"/"after") and temporal words ("now",
"was"). On one-line preferences that works. On a 1,000-character decision
those words are everywhere: on a real store 675 of 679 recorded contradictions
involved a long memory, and none of 8 sampled were contradictions. Each one put
a "contradicts" warning into agents' context and dropped the lower-ranked
memory of the pair from the surfaced packet.
"""
import math
import os
import time

import pytest
from _vec import requires_vec

from cairn.sqlite_store import EMBEDDING_DIM, SQLiteStore

pytestmark = requires_vec


def _unit(seed: float) -> list:
    raw = [math.sin(seed * (i + 1)) for i in range(EMBEDDING_DIM)]
    norm = math.sqrt(sum(x * x for x in raw))
    return [x / norm for x in raw]


def _near(base: list, cosine: float, seed: float = 9.0) -> list:
    other = _unit(seed)
    dot = sum(b * o for b, o in zip(base, other))
    ortho = [o - dot * b for b, o in zip(base, other)]
    norm = math.sqrt(sum(x * x for x in ortho))
    sin = math.sqrt(max(0.0, 1.0 - cosine * cosine))
    return [cosine * b + sin * (o / norm) for b, o in zip(base, ortho)]


@pytest.fixture
def store(tmp_path):
    home = tmp_path / ".cairn"
    home.mkdir()
    previous = os.environ.get("CAIRN_HOME")
    os.environ["CAIRN_HOME"] = str(home)
    s = SQLiteStore(db_path=home / "t.db")
    yield s
    s.close()
    if previous is None:
        os.environ.pop("CAIRN_HOME", None)
    else:
        os.environ["CAIRN_HOME"] = previous


def _contradicts_edges(store) -> int:
    return store._conn.execute(
        "SELECT COUNT(*) FROM edges WHERE edge_type = 'contradicts'").fetchone()[0]


@pytest.fixture
def detector_always_fires(monkeypatch):
    """Stand in for the heuristics firing, as they do on real long notes
    (confidence 0.42-0.45: "negation detected; opposing terms found; temporal
    update detected"). Records what the store asked it to judge."""
    import cairn.contradictions as contradictions
    asked = []

    def fake(new_content, candidates, **kwargs):
        asked.append((new_content, list(candidates)))
        return [contradictions.ContradictionResult(
            candidate_index=i, candidate_content=text, confidence=0.45,
            reason="negation detected; opposing terms found", similarity=0.6)
            for i, text in enumerate(candidates)]

    monkeypatch.setattr(contradictions, "detect_contradictions", fake)
    return asked


LONG_A = (
    "Checkout service retry policy: the payment client now retries idempotent calls three times with "
    "exponential backoff. Retries are enabled for gateway timeouts only; we add jitter before each attempt "
    "and never retry after a 4xx response. The operations dashboard shows the retry count per merchant, "
    "alerting stays on, and the previous fixed two-second delay was removed. The circuit breaker "
    "thresholds are read from configuration at start and updated without a restart; the client opens "
    "the breaker after five consecutive failures and closes it once a probe call succeeds."
)
LONG_B = (
    "Checkout service deploy checklist: the payment client image was updated to the new base image. "
    "Disable the canary after the smoke run, remove the old replica set, and do not open the feature flag "
    "before the schema migration finishes. Request logging is off for health probes; previously it was on. "
    "Stop the batch settlement job during the rollout and start it again after the dashboard is green. "
    "Include the merchant allow list in the config map, never deploy during the settlement window, and "
    "always keep one replica of the previous image until the on-call engineer accepts the release."
)
assert min(len(LONG_A), len(LONG_B)) > 500  # paragraph-length, like real engineering memories
BASE = _unit(3.0)


def _put(store, content, embedding, first=False, event_type="decision"):
    node = store.store(content=content, embedding=embedding, skip_inference=first,
                       metadata={"event_type": event_type, "project": "checkout"})
    time.sleep(0.01)
    return node


def test_long_notes_are_never_handed_to_the_heuristics(store, detector_always_fires):
    first = _put(store, LONG_A, BASE, first=True)
    second = _put(store, LONG_B, _near(BASE, 0.70))
    assert detector_always_fires == []
    assert _contradicts_edges(store) == 0
    for node in (first, second):
        meta = store.get_node(node, track_access=False).metadata
        assert "contradicts" not in meta and "contradicted_by" not in meta


def test_short_statement_is_not_judged_against_a_long_note(store, detector_always_fires):
    _put(store, LONG_A, BASE, first=True)
    _put(store, "Never retry checkout calls.", _near(BASE, 0.70))
    assert all(candidates == [] for _, candidates in detector_always_fires)
    assert _contradicts_edges(store) == 0


def test_short_opposing_statements_still_reach_the_heuristics(store, detector_always_fires):
    old = _put(store, "Always use light mode.", BASE, first=True, event_type="user_fact")
    new = _put(store, "Never use light mode.", _near(BASE, 0.70), event_type="user_fact")
    assert detector_always_fires and detector_always_fires[-1][1] == ["Always use light mode."]
    assert _contradicts_edges(store) == 1
    assert store.get_node(old, track_access=False).metadata["contradicted_by"][0]["node_id"] == new
