"""Automatic supersession hides a memory from retrieval, so it must be earned.

Regression suite for the 2026-11 store audit: three independent code paths
superseded any same-type neighbour at cosine >= 0.75-0.88, a bar the median
decision clears against an unrelated sibling on gte-modernbert. 557 valid
memories (standing team rules included) were hidden; 18 of 20 hand-judged
pairs were not contradictions.

Similarity is controlled exactly here: every embedding is built at a chosen
cosine to a base vector, so no test depends on a real model.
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


def _at_cosine(base: list, cosine: float, seed: float = 7.0) -> list:
    """A unit vector whose cosine similarity to *base* is exactly *cosine*."""
    other = _unit(seed)
    dot = sum(b * o for b, o in zip(base, other))
    ortho = [o - dot * b for b, o in zip(base, other)]
    norm = math.sqrt(sum(x * x for x in ortho))
    ortho = [x / norm for x in ortho]
    sin = math.sqrt(max(0.0, 1.0 - cosine * cosine))
    return [cosine * b + sin * o for b, o in zip(base, ortho)]


@pytest.fixture
def vec_store(tmp_path):
    home = tmp_path / ".cairn"
    home.mkdir()
    previous = os.environ.get("CAIRN_HOME")
    os.environ["CAIRN_HOME"] = str(home)
    store = SQLiteStore(db_path=home / "test.db")
    yield store
    store.close()
    if previous is None:
        os.environ.pop("CAIRN_HOME", None)
    else:
        os.environ["CAIRN_HOME"] = previous


def _store(store, content, embedding, *, event_type="decision", project="acme-web",
           first=False, **meta):
    node_id = store.store(
        content=content,
        metadata={"event_type": event_type, "project": project, **meta},
        embedding=embedding,
        skip_inference=first,  # the seed row has nothing to be compared against
    )
    time.sleep(0.01)  # distinct created_at ordering
    return node_id


def _status(store, node_id) -> str:
    return store._conn.execute(
        "SELECT status FROM memories WHERE node_id = ?", (node_id,)
    ).fetchone()[0]


def _log_rows(store, node_id) -> int:
    return store._conn.execute(
        "SELECT COUNT(*) FROM forgetting_log WHERE node_id = ?", (node_id,)
    ).fetchone()[0]


BASE = _unit(1.0)


class TestRelatedMemoriesSurvive:
    def test_sibling_decision_in_same_project_stays_active(self, vec_store):
        """cosine 0.80: the median distance between two unrelated decisions in one repo."""
        rule = _store(
            vec_store,
            "Team rule: search relevance is shown only as a numeric score; "
            "the words High/Medium/Low name the user's own priority.",
            BASE, first=True,
        )
        _store(
            vec_store,
            "Ranking tuning: the default score cutoff moved from 50 to 63 and a "
            "per-topic result cap (default 100) was added.",
            _at_cosine(BASE, 0.80),
        )
        assert _status(vec_store, rule) == "active"
        assert _log_rows(vec_store, rule) == 0

    def test_sibling_just_under_the_threshold_stays_active(self, vec_store):
        old = _store(vec_store, "Navigation screen review, round 8: decision = repair.",
                     BASE, project="fieldkit", first=True)
        _store(vec_store, "Settings screen integration, verification round 3: decision = repair.",
               _at_cosine(BASE, 0.89), project="fieldkit")
        assert _status(vec_store, old) == "active"

    def test_lesson_is_not_superseded_by_a_related_lesson(self, vec_store):
        old = _store(vec_store, "The launcher's icon cache kept a stale image across reinstalls.",
                     BASE, event_type="lesson_learned", project="fleet-ios", first=True)
        _store(vec_store, "The new OS release restyles flat PNG app icons with a depth gradient.",
               _at_cosine(BASE, 0.82), event_type="lesson_learned", project="fleet-ios")
        assert _status(vec_store, old) == "active"

    def test_near_duplicate_in_another_project_stays_active(self, vec_store):
        """Each repo keeps its own copy of a cross-platform decision."""
        android = _store(vec_store, "Share-page decisions (Android): build the public page.",
                         BASE, project="fleet-android", first=True)
        _store(vec_store, "Share-page decisions (iOS): build the public page.",
               _at_cosine(BASE, 0.97), project="fleet-ios")
        assert _status(vec_store, android) == "active"

    def test_project_scoped_memory_does_not_supersede_an_unscoped_one(self, vec_store):
        unscoped = _store(vec_store, "Always squash-merge feature branches.", BASE,
                          project=None, first=True)
        _store(vec_store, "Always squash-merge feature branches in acme-web.",
               _at_cosine(BASE, 0.97), project="acme-web")
        assert _status(vec_store, unscoped) == "active"

    def test_different_entity_is_never_superseded(self, vec_store):
        other = _store(vec_store, "Budget ceiling for the personal homelab is $40/month.", BASE,
                       project="shared", entity_id="personal", first=True)
        _store(vec_store, "Budget ceiling for the company homelab is $400/month.",
               _at_cosine(BASE, 0.97), project="shared", entity_id="acme")
        assert _status(vec_store, other) == "active"


class TestGenuineUpdatesStillSupersede:
    def test_refinement_in_same_project_supersedes(self, vec_store):
        plan = _store(vec_store, "Devices page PLAN: planned, not yet implemented.",
                      BASE, project="fieldkit", first=True)
        done = _store(vec_store, "Devices page implemented on branch devices-page.",
                      _at_cosine(BASE, 0.93), project="fieldkit")
        assert _status(vec_store, plan) == "superseded"
        meta = vec_store.get_node(plan, track_access=False).metadata
        assert meta.get("superseded_by") == done

    def test_path_and_slug_for_one_repo_count_as_the_same_project(self, vec_store, tmp_path):
        """A row written with a checkout path and one written with the slug are one project."""
        repo = tmp_path / "fieldkit"
        (repo / ".git").mkdir(parents=True)
        plan = _store(vec_store, "Picker states: planning decisions.", BASE,
                      project=str(repo), first=True)
        _store(vec_store, "Picker states implemented and verified on device.",
               _at_cosine(BASE, 0.93), project="fieldkit")
        assert _status(vec_store, plan) == "superseded"

    def test_preference_supersedes_a_matching_decision(self, vec_store):
        decision = _store(vec_store, "Post the Show HN on Tuesday morning.", BASE,
                          project="cairn", first=True)
        _store(vec_store, "Stop suggesting Hacker News launches.", _at_cosine(BASE, 0.93),
               event_type="user_preference", project="cairn")
        assert _status(vec_store, decision) == "superseded"

    def test_decision_does_not_supersede_a_preference(self, vec_store):
        preference = _store(vec_store, "Never suggest Hacker News launches.", BASE,
                            event_type="user_preference", project="cairn", first=True)
        _store(vec_store, "Post the Show HN on Tuesday morning.", _at_cosine(BASE, 0.93),
               project="cairn")
        assert _status(vec_store, preference) == "active"

    def test_explicit_correction_supersedes_regardless_of_similarity(self, vec_store):
        wrong = _store(vec_store, "emulator-5554 belongs to the CI device pool; never use it.",
                       BASE, event_type="lesson_learned", project="fleet-android", first=True)
        fix = _store(
            vec_store,
            f"CORRECTION to {wrong}: emulator-5554 and 5556 are local test devices, "
            "not CI pool devices.",
            _at_cosine(BASE, 0.40), event_type="lesson_learned", project="fleet-android",
        )
        assert _status(vec_store, wrong) == "superseded"
        assert vec_store.get_node(wrong, track_access=False).metadata["superseded_by"] == fix

    def test_merely_mentioning_another_memory_does_not_supersede_it(self, vec_store):
        context = _store(vec_store, "Merge queue batching was turned on for every repo.",
                         BASE, project="fleet-android", first=True)
        _store(vec_store, f"Follow-up to {context}: the same settings now apply to acme-site.",
               _at_cosine(BASE, 0.40), project="fleet-android")
        assert _status(vec_store, context) == "active"


class TestSupersessionIsRecordedOnce:
    def test_already_superseded_memory_is_not_superseded_again(self, vec_store):
        """One Aug memory was 'superseded' 33 times; the audit trail must not multiply."""
        v1 = _store(vec_store, "Bot protection: the CDN's free plan in front of the marketing site only.",
                    BASE, project="acme-site", first=True)
        v2 = _store(vec_store, "CDN free plan chosen; proxy the apex, www and api hosts.",
                    _at_cosine(BASE, 0.94, seed=11.0), project="acme-site")
        _store(vec_store, "CDN free plan kept; bot challenge mode stays off.",
               _at_cosine(BASE, 0.95, seed=13.0), project="acme-site")
        assert _status(vec_store, v1) == "superseded"
        assert _log_rows(vec_store, v1) == 1
        assert vec_store.get_node(v1, track_access=False).metadata["superseded_by"] == v2


class TestEpisodicDedup:
    def test_task_completion_is_not_swallowed_by_another_projects_memory(self, vec_store):
        """Embedding dedup used to return the neighbour's id and drop the new row,
        whatever its type or project."""
        other = _store(vec_store, "Decision: the review bot escalates instead of fixing CI.",
                       BASE, project="api-server", first=True)
        new = _store(vec_store, "Completed: the review bot escalated ticket 1703 to a maintainer.",
                     _at_cosine(BASE, 0.95), event_type="task_completion", project="fleet-android")
        assert new != other
        assert _status(vec_store, new) == "active"

    def test_repeat_of_the_same_task_in_one_project_still_dedups(self, vec_store):
        first = _store(vec_store, "Completed: nightly API-server backup verified restore path.",
                       BASE, event_type="task_completion", project="api-server", first=True)
        again = _store(vec_store, "Completed again: nightly API-server backup verified restore.",
                       _at_cosine(BASE, 0.95), event_type="task_completion", project="api-server")
        assert again == first
