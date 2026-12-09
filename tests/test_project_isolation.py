"""Project and entity isolation for cairn_query.

An agent that calls ``cairn_query(project="mxt", entity_id="mxt")`` must get
mxt's memories and nothing else. Two defects let other projects through:

* ``bridge.query`` only prepended the project name to the search text, so it
  never filtered, and
* the store's entity filter was ``entity_id = ? OR entity_id IS NULL``, so every
  memory stored without an entity (from any project) matched every
  entity-scoped query.

The corpus below is three projects that all write about the same topic (the
release pipeline), plus memories without an entity, memories without a project,
and a memory whose project was stored in a different case. Each test names the
channel or mode it guards.
"""
import re
from datetime import datetime, timedelta, timezone

import pytest

from cairn.server.handlers import HANDLERS

QUERY = "release pipeline signing keystore deploy"
_ID = re.compile(r"mem-[0-9a-f]{12}")


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _ids(text: str) -> set:
    return set(_ID.findall(text))


def _add(db, content, project, entity=None, event_type="decision"):
    """Store one memory; ``project=None`` stores it unscoped (a daemon started
    from ``/`` has no project, and ``store()`` would otherwise fall back to the
    test process's working directory)."""
    meta = {"event_type": event_type}
    if project:
        meta["project"] = project
    nid = db.store(content=content, metadata=meta, entity_id=entity, skip_inference=True)
    if project is None:
        db._conn.execute("UPDATE memories SET project = NULL WHERE node_id = ?", (nid,))
        db._conn.commit()
    return nid


@pytest.fixture
def db(_reset_bridge):
    from cairn.bridge import _get_store

    return _get_store()


@pytest.fixture
def corpus(db):
    ids = {}
    # --- mxt: the project the agent asks about -------------------------------
    ids["mxt_decision"] = _add(
        db,
        "mxt release pipeline: the Fastlane beta lane uploads to TestFlight only from main, "
        "after the Gradle assemble and signing steps.",
        "mxt", "mxt")
    ids["mxt_lesson"] = _add(
        db,
        "mxt deploy failed when the signing keystore path moved; the release pipeline now "
        "reads KEYSTORE_PATH from the CI secrets store.",
        "mxt", "mxt", event_type="lesson_learned")
    # Same project, stored without an entity.
    ids["mxt_no_entity"] = _add(
        db,
        "mxt release checklist: bump the build number, tag the commit and run the signing "
        "verification before the deploy.",
        "mxt")
    # --- other projects writing about the same topic -------------------------
    ids["billfold_decision"] = _add(
        db,
        "billfold-backend release pipeline deploys the Docker image to ECS after the migration "
        "job and the signing of the container manifest.",
        "billfold-backend", "billfold-backend")
    ids["billfold_lesson"] = _add(
        db,
        "billfold-backend deploy rolled back because the keystore secret was missing from the "
        "release pipeline task definition.",
        "billfold-backend", "billfold-backend", event_type="lesson_learned")
    ids["billfold_constraint"] = _add(
        db,
        "billfold-backend constraint: never deploy the release pipeline without the signing check.",
        "billfold-backend", "billfold-backend", event_type="constraint")
    ids["billfold_preference"] = _add(
        db,
        "billfold-backend preference: we should always sign the release pipeline artifacts "
        "before the deploy.",
        "billfold-backend", "billfold-backend", event_type="user_preference")
    # The third project's memory has no entity: the old filter matched it anyway.
    ids["pitwall_no_entity"] = _add(
        db,
        "pitwall release pipeline signs the Android bundle with the upload keystore and deploys "
        "to the internal track.",
        "pitwall")
    ids["ios_no_entity"] = _add(
        db,
        "tracqi-ios release pipeline: the Xcode Cloud signing certificate expired, so the deploy "
        "to TestFlight was blocked.",
        "tracqi-ios", event_type="lesson_learned")
    # --- unscoped memories ----------------------------------------------------
    ids["unscoped"] = _add(
        db,
        "General rule: never ship a release pipeline change on a Friday; signing keys rotate "
        "every quarter.",
        None)
    ids["unscoped_mxt_entity"] = _add(
        db,
        "Shared note filed under the mxt entity without a project: the release pipeline deploy "
        "needs the signing keystore.",
        None, "mxt")
    # --- project stored in another case --------------------------------------
    ids["mxt_upper"] = _add(
        db,
        "mxt hotfix release pipeline: skip the Gradle lint step, keep the signing and deploy steps.",
        "MXT", "mxt")
    return ids


def _query(arguments: dict) -> dict:
    import asyncio

    return asyncio.run(HANDLERS["cairn_query"](arguments))


MXT = {"mxt_decision", "mxt_lesson", "mxt_no_entity", "mxt_upper"}
MXT_WITH_ENTITY = {"mxt_decision", "mxt_lesson", "mxt_upper"}


def _names(corpus, ids):
    by_id = {v: k for k, v in corpus.items()}
    return {by_id.get(i, i) for i in ids}


def _assert_only(corpus, text, allowed, *, expect_any=True):
    found = _names(corpus, _ids(text))
    assert found <= allowed, f"leaked {sorted(found - allowed)} into:\n{text}"
    if expect_any:
        assert found, f"nothing returned:\n{text}"


class TestSemanticDefaultMode:
    def test_project_returns_only_that_project(self, corpus):
        text = _text(_query({"query": QUERY, "project": "mxt", "limit": 10}))
        _assert_only(corpus, text, MXT)

    def test_project_and_entity_return_only_that_projects_entity(self, corpus):
        """The call the Skeleton Crew agents make."""
        text = _text(_query({"query": QUERY, "project": "mxt", "entity_id": "mxt", "limit": 10}))
        _assert_only(corpus, text, MXT_WITH_ENTITY)

    def test_entity_alone_matches_only_that_entity(self, corpus):
        """Memories stored without an entity no longer match an entity query."""
        text = _text(_query({"query": QUERY, "entity_id": "mxt", "limit": 10}))
        _assert_only(corpus, text, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})

    def test_memory_without_a_project_never_matches_a_project_query(self, corpus):
        text = _text(_query({"query": QUERY, "project": "mxt", "limit": 10}))
        found = _names(corpus, _ids(text))
        assert not found & {"unscoped", "unscoped_mxt_entity"}

    def test_project_is_matched_case_insensitively(self, corpus):
        text = _text(_query({"query": QUERY, "project": "MxT", "limit": 10}))
        found = _names(corpus, _ids(text))
        assert "mxt_upper" in found
        assert found <= MXT

    def test_project_path_is_reduced_to_its_slug(self, corpus):
        text = _text(_query({"query": QUERY, "project": "/Users/ops/Projects/mxt", "limit": 10}))
        _assert_only(corpus, text, MXT)

    def test_other_projects_constraints_are_not_injected(self, corpus):
        """The 'Active Constraints' block is part of the answer, so it is scoped like it."""
        text = _text(_query({
            "query": "how should the release pipeline sign and deploy", "project": "mxt", "limit": 10,
        }))
        found = _names(corpus, _ids(text))
        assert "billfold_constraint" not in found, text

    def test_scoped_query_is_not_served_from_the_unscoped_cache(self, corpus):
        unscoped = _names(corpus, _ids(_text(_query({"query": QUERY, "limit": 10}))))
        assert unscoped - MXT, "the corpus should spread over projects without a filter"
        scoped = _text(_query({"query": QUERY, "project": "mxt", "limit": 10}))
        _assert_only(corpus, scoped, MXT)

    def test_explicit_temporal_range_does_not_open_a_side_door(self, corpus):
        now = datetime.now(timezone.utc)
        window = [(now - timedelta(days=1)).isoformat(), (now + timedelta(days=1)).isoformat()]
        text = _text(_query({
            "query": QUERY, "project": "mxt", "entity_id": "mxt", "temporal_range": window, "limit": 10,
        }))
        _assert_only(corpus, text, MXT_WITH_ENTITY)

    @pytest.mark.parametrize("mode", ["semantic", "unified", "phrase", "regex", "browse", "timeline"])
    def test_an_entity_id_that_cannot_match_is_an_error_not_a_wider_query(self, corpus, mode):
        result = _query({"mode": mode, "query": "release", "entity_id": "my entity!"})
        assert result.get("isError"), _text(result)

    def test_unscoped_query_still_spans_every_project(self, corpus):
        """Neither argument given: nothing is filtered."""
        found = _names(corpus, _ids(_text(_query({"query": QUERY, "limit": 25}))))
        assert {"billfold_decision", "pitwall_no_entity", "unscoped"} & found
        assert MXT & found


class TestInjectedPreferences:
    """Preferences are about the person, not a repository: the 'User Preferences'
    block is scoped by entity_id only, so an operator's preference recorded in
    repo B reaches a session in repo A, while a crew session's entity keeps the
    operator's preferences (entity ``personal``) out."""

    PREF_QUERY = "how should the release pipeline sign and deploy"

    @pytest.fixture
    def prefs(self, db, corpus):
        return {
            # the operator's preference, recorded while working in another repo
            "personal_other_repo": _add(
                db, "Operator preference: always sign the release pipeline artifacts before the deploy "
                    "and never skip the keystore check.",
                "claude-code-config", "personal", event_type="user_preference"),
            # another person/entity's preference
            "tracqi_other_repo": _add(
                db, "Tracqi preference: the release pipeline deploy should wait for the signing job "
                    "and the keystore rotation.",
                "billfold-backend", "tracqi", event_type="user_preference"),
            # a preference with no entity at all
            "no_entity": _add(
                db, "Preference without an entity: the release pipeline should sign the keystore "
                    "before the deploy.",
                "pitwall", event_type="user_preference"),
        }

    def test_preference_from_another_project_with_the_same_entity_is_injected(self, prefs):
        text = _text(_query({
            "query": self.PREF_QUERY, "project": "mxt", "entity_id": "personal", "limit": 10,
        }))
        found = _ids(text)
        assert prefs["personal_other_repo"] in found, text

    def test_preference_under_another_entity_is_not_injected(self, prefs):
        text = _text(_query({
            "query": self.PREF_QUERY, "project": "mxt", "entity_id": "personal", "limit": 10,
        }))
        found = _ids(text)
        assert prefs["tracqi_other_repo"] not in found, text
        assert prefs["no_entity"] not in found, text

    def test_a_crew_entity_does_not_receive_the_operators_preferences(self, prefs):
        text = _text(_query({
            "query": self.PREF_QUERY, "project": "mxt", "entity_id": "mxt", "limit": 10,
        }))
        found = _ids(text)
        assert not found & set(prefs.values()), text

    def test_structured_query_injects_by_entity_only(self, prefs):
        from cairn.bridge import query_structured

        got = {r["id"] for r in query_structured(
            self.PREF_QUERY, limit=10, project="mxt", entity_id="personal")}
        assert prefs["personal_other_repo"] in got
        assert not got & {prefs["tracqi_other_repo"], prefs["no_entity"]}

    def test_other_projects_constraints_stay_scoped_by_project(self, corpus):
        from cairn.bridge import query_structured

        got = {r["id"] for r in query_structured(
            self.PREF_QUERY, limit=10, project="mxt", entity_id="billfold-backend")}
        assert corpus["billfold_constraint"] not in got


class TestUnifiedMode:
    def test_unified_applies_project_and_entity(self, corpus):
        text = _text(_query({
            "mode": "unified", "query": QUERY, "project": "mxt", "entity_id": "mxt", "limit": 10,
        }))
        _assert_only(corpus, text, MXT_WITH_ENTITY)


class TestPhraseMode:
    def test_phrase_returns_only_that_project(self, corpus):
        text = _text(_query({"mode": "phrase", "query": "release pipeline", "project": "mxt"}))
        _assert_only(corpus, text, MXT)

    def test_phrase_entity_excludes_memories_without_one(self, corpus):
        text = _text(_query({
            "mode": "phrase", "query": "release pipeline", "project": "mxt", "entity_id": "mxt",
        }))
        found = _names(corpus, _ids(text))
        assert found <= MXT_WITH_ENTITY
        assert "mxt_decision" in found

    def test_phrase_entity_alone(self, corpus):
        text = _text(_query({"mode": "phrase", "query": "release pipeline", "entity_id": "mxt"}))
        _assert_only(corpus, text, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})

    def test_phrase_limit_is_taken_after_the_filter(self, db, corpus):
        """Newer memories from other projects must not crowd the project out."""
        for i in range(12):
            _add(db, f"service-{i:02d} release pipeline note {i}: the deploy waits for the signing job.",
                 f"service-{i:02d}", f"service-{i:02d}")
        text = _text(_query({"mode": "phrase", "query": "release pipeline", "project": "mxt", "limit": 3}))
        found = _names(corpus, _ids(text))
        assert found and found <= MXT
        assert len(found) == 3


class TestRegexMode:
    def test_regex_returns_only_that_project(self, corpus):
        text = _text(_query({"mode": "regex", "query": r"release (pipeline|checklist)", "project": "mxt"}))
        _assert_only(corpus, text, MXT)

    def test_regex_entity_excludes_memories_without_one(self, corpus):
        text = _text(_query({
            "mode": "regex", "query": r"release (pipeline|checklist)",
            "project": "mxt", "entity_id": "mxt",
        }))
        found = _names(corpus, _ids(text))
        assert found <= MXT_WITH_ENTITY
        assert "mxt_decision" in found


class TestBrowseMode:
    def test_recent_returns_only_that_project(self, corpus):
        text = _text(_query({"mode": "browse", "browse_by": "recent", "project": "mxt", "limit": 50}))
        _assert_only(corpus, text, MXT)

    def test_recent_with_entity(self, corpus):
        text = _text(_query({
            "mode": "browse", "browse_by": "recent", "project": "mxt", "entity_id": "mxt", "limit": 50,
        }))
        _assert_only(corpus, text, MXT_WITH_ENTITY)

    def test_by_type_returns_only_that_project(self, corpus):
        text = _text(_query({
            "mode": "browse", "browse_by": "type", "event_type": "decision", "project": "mxt", "limit": 50,
        }))
        found = _names(corpus, _ids(text))
        assert found == {"mxt_decision", "mxt_no_entity", "mxt_upper"}

    def test_by_type_entity_alone(self, corpus):
        text = _text(_query({
            "mode": "browse", "browse_by": "type", "event_type": "decision", "entity_id": "mxt", "limit": 50,
        }))
        found = _names(corpus, _ids(text))
        assert found == {"mxt_decision", "mxt_upper", "unscoped_mxt_entity"}

    def test_by_session_returns_only_that_project(self, db):
        a = db.store(content="mxt session note: the beta lane needs the signing keystore",
                     metadata={"event_type": "decision", "project": "mxt"},
                     session_id="shared-session", entity_id="mxt", skip_inference=True)
        b = db.store(content="billfold-backend session note: the ECS deploy needs the migration job",
                     metadata={"event_type": "decision", "project": "billfold-backend"},
                     session_id="shared-session", entity_id="billfold-backend", skip_inference=True)
        text = _text(_query({
            "mode": "browse", "browse_by": "session", "session_id": "shared-session", "project": "mxt",
        }))
        assert _ids(text) == {a}
        assert b not in text

    def test_browse_without_arguments_is_unchanged(self, corpus):
        text = _text(_query({"mode": "browse", "browse_by": "recent", "limit": 50}))
        assert len(_ids(text)) == len(corpus)


class TestTimelineMode:
    def test_timeline_returns_only_that_project(self, corpus):
        text = _text(_query({"mode": "timeline", "project": "mxt", "days": 7, "limit_per_day": 50}))
        assert "mxt" in text
        for other in ("billfold-backend", "pitwall", "tracqi-ios", "General rule", "Shared note"):
            assert other not in text, text

    def test_timeline_entity(self, corpus):
        text = _text(_query({"mode": "timeline", "project": "mxt", "entity_id": "mxt", "days": 7, "limit_per_day": 50}))
        assert "release checklist" not in text  # mxt_no_entity
        assert "Fastlane" in text  # mxt_decision

    def test_timeline_without_arguments_is_unchanged(self, corpus):
        text = _text(_query({"mode": "timeline", "days": 7, "limit_per_day": 50}))
        for name in ("mxt", "billfold-backend", "pitwall", "tracqi-ios", "General rule"):
            assert name in text


class TestFilterRunsBeforeTheLimit:
    @pytest.fixture
    def crowd(self, db, corpus):
        """Two dozen other services whose notes match the query better than mxt's."""
        for i in range(24):
            _add(db,
                 f"service-{i:02d} release pipeline signing keystore deploy: step {i} of the "
                 f"release pipeline signs with the keystore before the deploy.",
                 f"service-{i:02d}", f"service-{i:02d}")

    def test_project_filter_is_applied_before_the_result_limit(self, crowd, corpus):
        from cairn.bridge import query_structured

        got = {r["id"] for r in query_structured(QUERY, limit=3, project="mxt")}
        assert got <= {corpus[n] for n in MXT}
        assert len(got) == 3, f"expected the project's 3 best memories, got {len(got)}"

    def test_entity_filter_is_applied_before_the_result_limit(self, crowd, corpus):
        from cairn.bridge import query_structured

        got = {r["id"] for r in query_structured(QUERY, limit=3, entity_id="mxt")}
        allowed = {corpus[n] for n in MXT_WITH_ENTITY | {"unscoped_mxt_entity"}}
        assert got <= allowed
        assert len(got) == 3, f"expected the entity's 3 best memories, got {len(got)}"


class TestStructuredQuery:
    def test_query_structured_applies_project_and_entity(self, corpus):
        from cairn.bridge import query_structured

        got = {r["id"] for r in query_structured(QUERY, limit=10, project="mxt", entity_id="mxt")}
        assert got and got <= {corpus[n] for n in MXT_WITH_ENTITY}


class TestRetrievalChannels:
    """Each channel of the store's hybrid retrieval must hold the filter on its own;
    a safety net after fusion is not enough once a channel has spent its limit."""

    def _scope_ids(self, corpus, names):
        return {corpus[n] for n in names}

    def test_text_channel_filters_entity_and_project(self, db, corpus):
        got = {r.id for r in db._text_search(QUERY, limit=30, entity_id="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})
        got = {r.id for r in db._text_search(QUERY, limit=30, project="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT)

    def test_text_channel_like_fallback_filters_too(self, db, corpus):
        db._fts_available = False
        got = {r.id for r in db._text_search(QUERY, limit=30, entity_id="mxt", project="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY)

    def test_temporal_channel_filters_entity_and_project(self, db, corpus):
        now = datetime.now(timezone.utc)
        start, end = (now - timedelta(days=1)).isoformat(), (now + timedelta(days=1)).isoformat()
        got = {nid for nid, _ in db._temporal_search(start, end, limit=50, entity_id="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})
        got = {nid for nid, _ in db._temporal_search(start, end, limit=50, project="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT)

    def test_entity_match_channel_filters_entity_and_project(self, db, corpus):
        # "mxt" hits the project column of the mxt memories and the entity_id
        # column of the entity-only note; without a scope the channel returns both.
        unscoped = {nid for nid, _ in db._entity_term_search("mxt release", 50, {})}
        assert {corpus["mxt_no_entity"], corpus["unscoped_mxt_entity"]} <= unscoped

        got = {nid for nid, _ in db._entity_term_search("mxt release", 50, {}, project="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT)
        got = {nid for nid, _ in db._entity_term_search("mxt release", 50, {}, entity_id="mxt")}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})

    def test_vector_channel_filters_before_the_candidate_limit(self, db, corpus):
        from cairn.embedding import generate_embedding

        for i in range(30):
            _add(db, f"service-{i:02d} release pipeline signing keystore deploy number {i}.",
                 f"service-{i:02d}", f"service-{i:02d}")
        emb = generate_embedding(QUERY, mode="query")
        unfiltered = db._vec_query(emb, limit=10)
        project_rows = {
            r[0] for r in db._conn.execute("SELECT id FROM memories WHERE LOWER(project) = 'mxt'")
        }
        assert not {rowid for rowid, _ in unfiltered} & project_rows, \
            "the corpus must crowd mxt out of an unfiltered top 10"
        scoped = db._vec_query(emb, limit=10, project="mxt")
        assert {rowid for rowid, _ in scoped} == project_rows

    def test_vector_channel_without_the_vec0_extension_filters_too(self, db, corpus):
        from cairn.embedding import generate_embedding

        emb = generate_embedding(QUERY, mode="query")
        project_rows = {
            r[0] for r in db._conn.execute("SELECT id FROM memories WHERE LOWER(project) = 'mxt'")
        }
        db._vec_available = False
        got = db._vec_query(emb, limit=50, project="mxt")
        assert {rowid for rowid, _ in got} == project_rows
        entity_rows = {r[0] for r in db._conn.execute("SELECT id FROM memories WHERE entity_id = 'mxt'")}
        got = db._vec_query(emb, limit=50, entity_id="mxt")
        assert {rowid for rowid, _ in got} == entity_rows

    def test_scoped_vector_query_survives_a_vec0_that_rejects_the_rowid_constraint(
        self, db, corpus, monkeypatch
    ):
        from cairn.embedding import generate_embedding
        from cairn.sqlite_store import _search

        emb = generate_embedding(QUERY, mode="query")
        project_rows = {
            r[0] for r in db._conn.execute("SELECT id FROM memories WHERE LOWER(project) = 'mxt'")
        }

        def _refuse(_embedding):
            raise RuntimeError("vec0 without rowid IN support")

        monkeypatch.setattr(_search, "_serialize_f32", _refuse)
        got = db._vec_query(emb, limit=50, project="mxt")
        assert {rowid for rowid, _ in got} == project_rows

    def test_graph_neighbours_from_other_projects_are_not_pulled_in(self, db, corpus, monkeypatch):
        from cairn.sqlite_store import _query

        # A lexically sharp query short-circuits before graph expansion.
        monkeypatch.setattr(_query, "STRONG_SIGNAL_THRESHOLD", 99.0)
        others = ("billfold_decision", "billfold_lesson", "pitwall_no_entity", "ios_no_entity")
        for other in others:
            for mine in ("mxt_decision", "mxt_lesson", "mxt_no_entity"):
                db.add_edge(corpus[mine], corpus[other], "related", 1.0)
        got = {r.id for r in db.query(QUERY, limit=10, strict_project="mxt", use_cache=False)}
        assert got and got <= self._scope_ids(corpus, MXT)
        got = {r.id for r in db.query(QUERY, limit=10, entity_id="mxt", use_cache=False)}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY | {"unscoped_mxt_entity"})

    def test_query_expansion_variants_are_scoped_too(self, db, corpus, monkeypatch):
        import cairn.query_expansion as qe
        from cairn.sqlite_store import _query

        monkeypatch.setattr(_query, "STRONG_SIGNAL_THRESHOLD", 99.0)  # expansion runs after the shortcut
        monkeypatch.setattr(qe, "is_expansion_enabled", lambda: True)
        monkeypatch.setattr(qe, "expand_query", lambda q, include_hyde=False, max_variants=3: {
            "lex": ["signing keystore rotation"], "vec": ["how the app gets signed and shipped"], "hyde": "",
        })
        calls = []

        def _spy(name):
            original = getattr(db, name)

            def spy(*args, **kwargs):
                calls.append((name, kwargs.get("project"), kwargs.get("entity_id")))
                return original(*args, **kwargs)

            monkeypatch.setattr(db, name, spy)

        _spy("_text_search")
        _spy("_vec_query")
        db.query(QUERY, limit=10, strict_project="mxt", entity_id="mxt", use_cache=False)
        # the query itself and one variant, in both channels
        assert [c[0] for c in calls].count("_text_search") >= 2
        assert [c[0] for c in calls].count("_vec_query") >= 2
        assert all(project == "mxt" and entity == "mxt" for _, project, entity in calls), calls

    def test_final_check_holds_when_a_channel_ignores_the_scope(self, db, corpus, monkeypatch):
        """A channel added or changed later that forgets the scope must not leak."""
        for name in ("_text_search", "_temporal_search", "_vec_query", "_entity_term_search"):
            original = getattr(db, name)

            def blind(*args, _original=original, **kwargs):
                kwargs.pop("project", None)
                kwargs.pop("entity_id", None)
                return _original(*args, **kwargs)

            monkeypatch.setattr(db, name, blind)
        now = datetime.now(timezone.utc)
        window = ((now - timedelta(days=1)).isoformat(), (now + timedelta(days=1)).isoformat())
        got = {r.id for r in db.query(QUERY + " mxt", limit=10, strict_project="mxt", entity_id="mxt",
                                       temporal_range=window, use_cache=False)}
        assert got and got <= self._scope_ids(corpus, MXT_WITH_ENTITY)
