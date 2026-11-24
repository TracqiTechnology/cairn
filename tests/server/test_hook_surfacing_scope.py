"""End-to-end surfacing scope: the hook knows a directory, memories know a slug.

The hook-server unit tests mock the packet builder, so nothing ever exercised
the scope a real payload produces. For three months the ambient loop sent the
session's cwd as the project, exact-matched it against slug-tagged memories,
dropped every one of them, and injected whatever unscoped rows were left. A
replay over five repositories surfaced 0 of 16 memories from the session's own
project. These tests run the real builder against a real store.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from cairn import project_scope
from cairn.server import hook_server as H


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"},
    )


@pytest.fixture
def worktree(tmp_path):
    """Main checkout ``acme-web`` + linked worktree ``sparrow`` (a layout agent hosts use)."""
    main = tmp_path / "Projects" / "acme-web"
    main.mkdir(parents=True)
    _git(main, "init", "-q")
    (main / "README.md").write_text("x")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    tree = tmp_path / "workspaces" / "acme-web" / "sparrow"
    tree.parent.mkdir(parents=True)
    _git(main, "worktree", "add", "-q", str(tree), "-b", "feature")
    (tree / "src" / "features" / "invoices").mkdir(parents=True)
    return tree


@pytest.fixture
def store(_reset_bridge):
    project_scope.reset_cache()
    H._last_surfaced.clear()
    H._last_project_surfaced.clear()
    from cairn.bridge import _get_store
    yield _get_store()
    H._last_surfaced.clear()
    H._last_project_surfaced.clear()
    project_scope.reset_cache()


def _payload(cwd: Path, file_path: Path, session_id: str = "sess-1") -> dict:
    return {"project": str(cwd), "cwd": str(cwd), "session_id": session_id,
            "tool_input": json.dumps({"file_path": str(file_path)})}


def _access_count(store, node_id) -> int:
    return store._conn.execute(
        "SELECT access_count FROM memories WHERE node_id = ?", (node_id,)
    ).fetchone()[0]


PANEL_DECISION = (
    "Invoice panel panel decision: InvoicePanel runs the totals check once on the "
    "selected customer's row under 'Line items'; the invoices page never re-runs it on re-render."
)


class TestProjectScope:
    def test_worktree_session_surfaces_its_repos_slug_tagged_memory(self, store, worktree):
        node = store.store(content=PANEL_DECISION,
                           metadata={"event_type": "decision", "project": "acme-web"})
        block = H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx"))
        assert node[:12] in block, f"slug-tagged project memory was not surfaced:\n{block!r}"

    def test_another_projects_memory_is_not_surfaced(self, store, worktree):
        other = store.store(content=PANEL_DECISION.replace("Invoice panel", "Invoice panel (iOS)"),
                            metadata={"event_type": "decision", "project": "acme-ios"})
        block = H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx"))
        assert other[:12] not in block

    def test_memory_stored_from_the_worktree_path_is_found_by_slug_scope(self, store, worktree):
        """A session digest is stored with the cwd; it must land on the repo's slug."""
        node = store.store(content=PANEL_DECISION,
                           metadata={"event_type": "decision", "project": str(worktree)})
        project = store._conn.execute(
            "SELECT project FROM memories WHERE node_id = ?", (node,)).fetchone()[0]
        assert project == "acme-web"


class TestQueryConstruction:
    @pytest.fixture
    def calls(self, monkeypatch, store):
        """Record what the hook asks the packet builder for."""
        from cairn.server import context_handlers as ctx
        seen = []

        def _builder(db, **kwargs):
            seen.append(kwargs)
            return {"packet_markdown": "", "memories_used": [], "metrics": {}}

        monkeypatch.setattr(ctx, "build_context_packet", _builder)
        return seen

    def test_briefing_query_names_the_project_not_the_worktree(self, calls, worktree):
        H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx"))
        planning = [c for c in calls if c.get("mode") == "planning"]
        assert len(planning) == 1
        assert planning[0]["task"].startswith("acme web ")
        assert "sparrow" not in planning[0]["task"]
        assert planning[0]["scope"]["project"] == "acme-web"

    def test_every_pass_is_scoped_by_slug(self, calls, worktree):
        H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx"))
        assert calls and all(c["scope"]["project"] == "acme-web" for c in calls)

    def test_file_outside_any_project_gets_no_file_context_pass(self, calls, worktree, tmp_path):
        """Plan files and scratchpads produced queries like 'quiet harbor plans'."""
        plan = tmp_path / "home" / ".claude" / "plans" / "quiet-harbor.md"
        plan.parent.mkdir(parents=True)
        H._do_surface(_payload(worktree, plan))
        assert [c for c in calls if c.get("mode") == "before_edit"] == []

    def test_file_in_another_repo_is_scoped_to_that_repo(self, calls, worktree, tmp_path):
        other = tmp_path / "Projects" / "api-server"
        (other / ".git").mkdir(parents=True)
        (other / "src").mkdir()
        H._do_surface(_payload(worktree, other / "src" / "ShareController.kt"))
        before_edit = [c for c in calls if c.get("mode") == "before_edit"]
        assert len(before_edit) == 1
        assert before_edit[0]["scope"]["project"] == "api-server"

    def test_seed_query_does_not_repeat_the_file_tokens(self):
        from cairn.server.context_handlers import _packet_query_text
        text = _packet_query_text("pr body scratchpad", ["/work/scratchpad/pr-body.md"])
        assert text == "pr body scratchpad"


class TestAccounting:
    def test_only_rendered_memories_count_as_accessed(self, store, worktree):
        """Retrieval candidates that never reach the model must not look 'used':
        access counts feed decay, and the old loop kept its own noise alive."""
        shown = store.store(content=PANEL_DECISION,
                            metadata={"event_type": "decision", "project": "acme-web"})
        hidden = store.store(content=PANEL_DECISION.replace("Invoice panel", "Invoice panel (iOS)"),
                             metadata={"event_type": "decision", "project": "acme-ios"})
        before = (_access_count(store, shown), _access_count(store, hidden))
        block = H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx"))
        assert shown[:12] in block
        assert _access_count(store, shown) == before[0] + 1
        assert _access_count(store, hidden) == before[1]

    def test_surfacing_is_logged_with_project_session_and_what_was_shown(self, store, worktree):
        shown = store.store(content=PANEL_DECISION,
                            metadata={"event_type": "decision", "project": "acme-web"})
        H._do_surface(_payload(worktree, worktree / "src/features/invoices/InvoicePanel.tsx",
                               session_id="sess-42"))
        rows = store._conn.execute(
            "SELECT surfacing_context, session_id, project, surfaced_ids FROM query_log ORDER BY id"
        ).fetchall()
        assert rows, "ambient surfacing left no trace in query_log"
        file_edit = [r for r in rows if r[0] == "file_edit"]
        assert file_edit and file_edit[0][1:3] == ("sess-42", "acme-web")
        assert shown in json.loads(file_edit[0][3])
