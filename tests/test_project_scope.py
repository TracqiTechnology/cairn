"""Project identity: a path and a slug must resolve to the same project."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from cairn import project_scope
from cairn.project_scope import repo_root, resolve_project, same_project


@pytest.fixture(autouse=True)
def _fresh_cache():
    project_scope.reset_cache()
    yield
    project_scope.reset_cache()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"},
    )


@pytest.fixture
def repo_with_worktree(tmp_path):
    """A main checkout named ``acme-web`` plus a linked worktree ``sparrow``."""
    main = tmp_path / "Projects" / "acme-web"
    main.mkdir(parents=True)
    _git(main, "init", "-q")
    (main / "README.md").write_text("x")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    worktree = tmp_path / "workspaces" / "acme-web" / "sparrow"
    worktree.parent.mkdir(parents=True)
    _git(main, "worktree", "add", "-q", str(worktree), "-b", "feature")
    (worktree / "src" / "features").mkdir(parents=True)
    return main, worktree


def _write_config(tmp_cairn_dir: Path, projects: dict) -> None:
    (tmp_cairn_dir / "config.json").write_text(json.dumps({"projects": projects}))
    project_scope.reset_cache()


def test_slug_passes_through_unchanged(tmp_cairn_dir):
    assert resolve_project("acme-web") == "acme-web"
    assert resolve_project("org/repo") == "org/repo"


def test_empty_values_have_no_project(tmp_cairn_dir):
    assert resolve_project(None) == ""
    assert resolve_project("   ") == ""


def test_filesystem_root_and_home_are_not_projects(tmp_cairn_dir):
    assert resolve_project("/") == ""
    assert resolve_project("~") == ""


def test_main_checkout_resolves_to_its_directory_name(tmp_cairn_dir, repo_with_worktree):
    main, _ = repo_with_worktree
    assert resolve_project(str(main)) == "acme-web"


def test_worktree_rolls_up_to_the_main_checkout(tmp_cairn_dir, repo_with_worktree):
    """The worktree directory is called ``sparrow``; its project is the repo."""
    main, worktree = repo_with_worktree
    assert repo_root(str(worktree)) == str(main.resolve())
    assert resolve_project(str(worktree)) == "acme-web"
    assert resolve_project(str(worktree / "src" / "features")) == "acme-web"


def test_path_and_slug_name_the_same_project(tmp_cairn_dir, repo_with_worktree):
    _, worktree = repo_with_worktree
    assert same_project(str(worktree), "acme-web")
    assert not same_project(str(worktree), "acme-api")
    assert not same_project(str(worktree), None)


def test_configured_path_overrides_the_directory_name(tmp_cairn_dir, repo_with_worktree):
    """Two repos can share a directory name (android/ios ``Fleet``); config disambiguates."""
    main, worktree = repo_with_worktree
    _write_config(tmp_cairn_dir, {"paths": {str(main): "acme-frontend"}})
    assert resolve_project(str(main)) == "acme-frontend"
    assert resolve_project(str(worktree)) == "acme-frontend"


def test_configured_root_claims_paths_that_no_longer_exist(tmp_cairn_dir, tmp_path):
    root = tmp_path / "worktrees" / "Fleet"
    _write_config(tmp_cairn_dir, {"paths": {str(root): "fleet-android"}})
    assert resolve_project(str(root / "feature-1144-planning")) == "fleet-android"


def test_aliases_fold_legacy_slugs(tmp_cairn_dir):
    _write_config(tmp_cairn_dir, {"aliases": {"fleet-ios": "fleet-ios"}})
    assert resolve_project("fleet-ios") == "fleet-ios"
    assert resolve_project("fleet-ios") == "fleet-ios"


def test_symlinked_checkout_matches_configured_real_path(tmp_cairn_dir, repo_with_worktree, tmp_path):
    main, _ = repo_with_worktree
    link = tmp_path / "link-to-projects"
    link.symlink_to(main.parent, target_is_directory=True)
    _write_config(tmp_cairn_dir, {"paths": {str(link / "acme-web"): "bw"}})
    assert resolve_project(str(main)) == "bw"
    assert resolve_project(str(link / "acme-web")) == "bw"


def test_config_edits_are_picked_up_without_restart(tmp_cairn_dir, repo_with_worktree):
    main, _ = repo_with_worktree
    assert resolve_project(str(main)) == "acme-web"
    cfg = tmp_cairn_dir / "config.json"
    cfg.write_text(json.dumps({"projects": {"paths": {str(main): "renamed"}}}))
    os.utime(cfg, (cfg.stat().st_atime, cfg.stat().st_mtime + 5))
    assert resolve_project(str(main)) == "renamed"
