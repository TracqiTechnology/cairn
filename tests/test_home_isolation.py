"""The test suite must never fall back to the developer's real ~/.cairn."""
import os
from pathlib import Path


def _real_home() -> Path:
    return (Path.home() / ".cairn").resolve()


def test_tmp_cairn_dir_fixture_round_trip(tmp_cairn_dir):
    assert Path(os.environ["CAIRN_HOME"]).resolve() == tmp_cairn_dir.resolve()


def test_cairn_home_is_pinned_away_from_the_real_store():
    """Holds before AND after any fixture that pops CAIRN_HOME on teardown."""
    home = os.environ.get("CAIRN_HOME")
    assert home, "CAIRN_HOME unset: code under test would default to ~/.cairn"
    assert Path(home).resolve() != _real_home()


def test_default_store_path_is_not_the_real_store(monkeypatch):
    """A store built with no explicit path lands in the pinned test home."""
    from cairn.sqlite_store import SQLiteStore

    store = SQLiteStore()
    try:
        assert _real_home() not in store.db_path.resolve().parents
    finally:
        store.close()
