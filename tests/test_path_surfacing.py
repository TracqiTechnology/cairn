"""File-keyed surfacing: opening a file shows the memories that name it.

Similarity search on a filename ("Service kt") finds memories that sound like
the file, not the ones about it. Memories carry ``metadata.paths`` (written by
the agent, or read off the text), so the first time a session reads or edits
a file, the memories that name it are shown by exact path, with a note when
the file has changed since the memory was written.
"""
import json
import os
import subprocess

import pytest

FILE = "app/src/main/java/com/tracqi/TimingService.kt"
RULE = ("Never call runBlocking in TimingService: app/src/main/java/com/tracqi/TimingService.kt "
        "runs on the main thread and ANRs on long sessions.")


def _git(repo, *args, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e.x",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e.x")
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


@pytest.fixture
def repo(tmp_path, tmp_cairn_dir, monkeypatch):
    r = tmp_path / "OBD2"
    (r / os.path.dirname(FILE)).mkdir(parents=True)
    (r / FILE).write_text("class TimingService\n")
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init", date="2026-01-01T00:00:00+00:00")
    (tmp_cairn_dir / "config.json").write_text(json.dumps({"projects": {"paths": {str(r): "obd2-android"}}}))
    return r


@pytest.fixture
def db(repo, monkeypatch):
    from cairn.bridge import _get_store, reset_memory
    import cairn.embedding
    from cairn.server import hook_server as H
    reset_memory()
    monkeypatch.setattr(cairn.embedding, "generate_embedding", lambda text, *a, **k: [0.0] * 768)
    H._last_surfaced.clear(); H._last_project_surfaced.clear(); H._path_surfaced.clear()
    yield _get_store()
    reset_memory()


def _open(repo, session="s1", tool="Read"):
    from cairn.server import hook_server as H
    return H._do_surface({"tool_name": tool, "tool_input": json.dumps({"file_path": str(repo / FILE)}),
                          "session_id": session, "cwd": str(repo)})


def _put(db, content, project="obd2-android", event_type="lesson_learned", **meta):
    return db.store(content=content, metadata={"event_type": event_type, "project": project, **meta},
                    skip_inference=True)


def test_opening_a_file_shows_the_memories_that_name_it(repo, db):
    nid = _put(db, RULE)
    block = _open(repo)
    assert f"About {FILE}" in block
    assert nid[:12] in block
    assert "Never call runBlocking in TimingService" in block


def test_a_path_written_relative_to_a_subproject_still_matches(repo, db):
    nid = _put(db, "Keep the foreground notification channel id stable.",
               paths=["src/main/java/com/tracqi/TimingService.kt"])
    assert nid[:12] in _open(repo)


def test_the_same_file_is_shown_once_per_session(repo, db):
    _put(db, RULE)
    assert "About" in _open(repo, "s1")
    assert "About" not in _open(repo, "s1", tool="Edit")
    assert "About" in _open(repo, "s2")


def test_another_projects_memory_about_a_same_named_path_is_not_shown(repo, db):
    _put(db, RULE, project="tracqi-ios")
    assert "About" not in _open(repo)


def test_a_memory_older_than_the_files_last_change_is_marked(repo, db):
    _put(db, RULE)
    (repo / FILE).write_text("class TimingService { /* moved off main */ }\n")
    _git(repo, "commit", "-q", "-am", "move off main", date="2099-01-01T00:00:00+00:00")
    block = _open(repo)
    assert "changed since" in block


def test_a_current_memory_is_not_marked(repo, db):
    _put(db, RULE)
    assert "changed since" not in _open(repo)


def _bash(repo, command, session="s-bash"):
    from cairn.server import hook_server as H
    return H._do_surface({"tool_name": "Bash", "tool_input": json.dumps({"command": command}),
                          "session_id": session, "cwd": str(repo)})


def test_a_bash_read_of_the_file_shows_its_memories(repo, db):
    """Agents read and edit through Bash (sed -n, grep, sed -i) as often as
    through Read/Edit; on the regression bench, every agent did. The path
    pass must see those files too."""
    nid = _put(db, RULE)
    assert nid[:12] in _bash(repo, f"sed -n '1,40p' {FILE}")


def test_a_bash_command_after_cd_resolves_relative_paths(repo, db):
    nid = _put(db, RULE)
    block = _bash(repo, "cd app/src && grep -n runBlocking main/java/com/tracqi/TimingService.kt | head")
    assert nid[:12] in block


def test_a_bash_command_naming_no_file_surfaces_nothing(repo, db):
    _put(db, RULE)
    assert "About" not in _bash(repo, "git status && ls app")
