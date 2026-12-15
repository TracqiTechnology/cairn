"""Verified model download: the sha256 check is the guarantee that a download
IS the intended model. Corrupt/wrong bytes must fail loudly, never install."""

import hashlib
import io
import os
import random
import threading
import time

import pytest

import cairn.model_download as MD


class _FakeResp:
    """Minimal urlopen() context-manager stand-in."""

    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._buf.read(n)


def _serve(monkeypatch, data: bytes):
    monkeypatch.setattr(MD.urllib.request, "urlopen", lambda req, timeout=60: _FakeResp(data))


def test_download_one_verifies_good_checksum(monkeypatch, tmp_path):
    data = b"the intended model bytes"
    _serve(monkeypatch, data)
    dest = tmp_path / "model.onnx"
    MD._download_one("https://x/model.onnx", dest, hashlib.sha256(data).hexdigest(), quiet=True)
    assert dest.read_bytes() == data
    assert [p.name for p in tmp_path.iterdir()] == ["model.onnx"]  # no temp file left behind


def test_download_one_rejects_bad_checksum(monkeypatch, tmp_path):
    _serve(monkeypatch, b"WRONG MODEL bytes")
    dest = tmp_path / "model.onnx"
    with pytest.raises(MD.ModelDownloadError, match="Checksum mismatch"):
        MD._download_one("https://x/model.onnx", dest, hashlib.sha256(b"expected").hexdigest(), quiet=True)
    assert not dest.exists()  # never installed
    assert list(tmp_path.iterdir()) == []  # bad temp file removed


# --- concurrent downloads ---------------------------------------------------
#
# The reranker is fetched lazily on first use, so two processes (or threads)
# routinely download the same model into the same directory at once. Each
# download must be isolated from the others, and what lands at `dest` must be
# the verified model no matter how the downloads interleave.

_CHUNK = 64 * 1024


def _model_bytes() -> bytes:
    """Deterministic, incompressible stand-in for an ONNX file (8 chunks)."""
    return b"\x08\x08\x12\x07pytorch" + random.Random(20261215).randbytes(8 * _CHUNK - 11)


class _SlowResp(_FakeResp):
    """Serves `data` one chunk per read(), and can park the caller mid-stream
    so that two downloads provably overlap instead of racing the scheduler."""

    def __init__(self, data: bytes, *, park_before_read=None, parked=None, resume=None, on_eof=None):
        super().__init__(data)
        self._data = data
        self._pos = 0
        self._reads = 0
        self._park_before_read = park_before_read
        self._parked = parked
        self._resume = resume
        self._on_eof = on_eof

    def read(self, n=-1):
        if self._park_before_read is not None and self._reads == self._park_before_read:
            self._parked.set()
            if not self._resume.wait(20):
                raise RuntimeError("test harness: parked download was never resumed")
        self._reads += 1
        chunk = self._data[self._pos : self._pos + _CHUNK]
        self._pos += len(chunk)
        if not chunk and self._on_eof is not None:
            self._on_eof()
        return chunk


def _serve_in_order(monkeypatch, responses):
    """Each urlopen() call gets the next response, whichever thread makes it."""
    it = iter(responses)
    lock = threading.Lock()

    def fake_urlopen(req, timeout=60):
        with lock:
            return next(it)

    monkeypatch.setattr(MD.urllib.request, "urlopen", fake_urlopen)


def _download_in_thread(url, dest, sha, outcomes, key):
    def run():
        try:
            MD._download_one(url, dest, sha, quiet=True)
            outcomes[key] = None
        except BaseException as e:  # noqa: BLE001 - the test inspects the outcome
            outcomes[key] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_concurrent_downloads_never_install_a_corrupt_file(monkeypatch, tmp_path):
    """Download A is four chunks in when download B starts; A finishes while B
    is still mid-stream. Whatever B did to its own file, the model A installed
    must be the verified one, and B must succeed or fail cleanly."""
    data = _model_bytes()
    expected = hashlib.sha256(data).hexdigest()
    dest = tmp_path / "model.onnx"

    a_parked, b_parked = threading.Event(), threading.Event()
    release_a, release_b = threading.Event(), threading.Event()
    _serve_in_order(monkeypatch, [
        _SlowResp(data, park_before_read=4, parked=a_parked, resume=release_a),  # A: parks after 4 chunks
        _SlowResp(data, park_before_read=0, parked=b_parked, resume=release_b),  # B: parks before its first
    ])

    outcomes: dict = {}
    threads = []
    try:
        threads.append(_download_in_thread("https://x/model.onnx", dest, expected, outcomes, "A"))
        assert a_parked.wait(20), "download A never reached its park point"
        threads.append(_download_in_thread("https://x/model.onnx", dest, expected, outcomes, "B"))
        assert b_parked.wait(20), "download B never reached its park point"

        release_a.set()
        threads[0].join(20)
        assert not threads[0].is_alive(), "download A hung"
        assert outcomes["A"] is None, f"download A failed: {outcomes['A']!r}"
        assert dest.exists(), "download A reported success but installed nothing"
        assert hashlib.sha256(dest.read_bytes()).hexdigest() == expected, (
            "download A installed a corrupt model.onnx while download B was still writing"
        )

        release_b.set()
        threads[1].join(20)
        assert not threads[1].is_alive(), "download B hung"
    finally:
        release_a.set()
        release_b.set()

    assert outcomes["B"] is None or isinstance(outcomes["B"], MD.ModelDownloadError), (
        f"download B failed uncleanly: {outcomes['B']!r}"
    )
    assert hashlib.sha256(dest.read_bytes()).hexdigest() == expected
    assert [p.name for p in tmp_path.iterdir()] == ["model.onnx"]  # no temp file left behind


def test_download_one_verifies_the_bytes_on_disk_not_the_stream(monkeypatch, tmp_path):
    """The stream hashes correctly, but the file it was written to is damaged
    before install (another writer truncated it). The on-disk file is what gets
    installed, so the on-disk file is what must be verified."""
    data = _model_bytes()
    dest = tmp_path / "model.onnx"

    def damage_every_other_file():
        for p in tmp_path.iterdir():
            if p != dest:
                os.truncate(p, p.stat().st_size // 2)

    _serve_in_order(monkeypatch, [_SlowResp(data, on_eof=damage_every_other_file)])
    with pytest.raises(MD.ModelDownloadError, match="Checksum mismatch"):
        MD._download_one("https://x/model.onnx", dest, hashlib.sha256(data).hexdigest(), quiet=True)
    assert not dest.exists()  # a damaged file is never installed
    assert list(tmp_path.iterdir()) == []  # and its temp file is removed


def test_download_one_cleans_up_when_the_stream_breaks(monkeypatch, tmp_path):
    """A connection that drops mid-download must not leave a partial file behind."""
    data = _model_bytes()
    dest = tmp_path / "model.onnx"

    class _Dropping(_SlowResp):
        def read(self, n=-1):
            if self._reads == 3:
                raise ConnectionResetError("peer reset the connection")
            return super().read(n)

    _serve_in_order(monkeypatch, [_Dropping(data)])
    with pytest.raises(ConnectionResetError):
        MD._download_one("https://x/model.onnx", dest, hashlib.sha256(data).hexdigest(), quiet=True)
    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []


def test_download_one_sweeps_abandoned_temp_files_but_not_live_ones(monkeypatch, tmp_path):
    """A killed download leaves its temp file behind (hundreds of MB for the
    embedder). The next download of that file reclaims it, but never touches a
    temp file another download is still writing, nor another file's temp."""
    data = _model_bytes()
    dest = tmp_path / "model.onnx"
    two_hours_ago = time.time() - 2 * 3600

    abandoned = tmp_path / "model.onnx.0123456789abcdef.tmp"  # killed download
    legacy = tmp_path / "model.onnx.tmp"  # fixed name used by earlier releases
    live = tmp_path / "model.onnx.fedcba9876543210.tmp"  # another download, still writing
    other = tmp_path / "config.json.0123456789abcdef.tmp"  # belongs to a different file
    other_old = tmp_path / "model.onnx_data.0123456789abcdef.tmp"  # a different file sharing our prefix
    for p in (abandoned, legacy, live, other, other_old):
        p.write_bytes(b"partial")
    for p in (abandoned, legacy, other, other_old):
        os.utime(p, (two_hours_ago, two_hours_ago))

    _serve_in_order(monkeypatch, [_SlowResp(data)])
    MD._download_one("https://x/model.onnx", dest, hashlib.sha256(data).hexdigest(), quiet=True)

    assert dest.read_bytes() == data
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [dest.name, live.name, other.name, other_old.name]
    )


def test_download_model_full_flow_verifies(monkeypatch, tmp_path):
    """A whole model downloads + verifies from fake sources."""
    files = {"model.onnx": b"MODEL", "config.json": b"{}"}
    manifest = {
        "toy-model": {
            "dir": "toy-onnx",
            "sidecar": None,
            "files": [
                {"name": n, "asset": f"toy-onnx__{n}", "sha256": hashlib.sha256(b).hexdigest(),
                 "size": len(b), "hf_url": f"https://hf/{n}"}
                for n, b in files.items()
            ],
        }
    }
    monkeypatch.setattr(MD, "MODELS", manifest)
    monkeypatch.setattr(MD, "models_root", lambda: tmp_path)

    def fake_urlopen(req, timeout=60):
        # asset name is the last path segment; map back to the file bytes
        name = req.full_url.rsplit("__", 1)[-1] if "__" in req.full_url else req.full_url.rsplit("/", 1)[-1]
        return _FakeResp(files[name])

    monkeypatch.setattr(MD.urllib.request, "urlopen", fake_urlopen)

    d = MD.download_model("toy-model", quiet=True)
    assert (d / "model.onnx").read_bytes() == b"MODEL"
    assert MD.is_model_present("toy-model")


def test_ensure_model_returns_present_without_download(monkeypatch):
    monkeypatch.setattr(MD, "is_model_present", lambda name: True)
    monkeypatch.setattr(MD, "model_dir", lambda name: "/already/here")
    # If it tried to download, this would explode:
    monkeypatch.setattr(MD, "download_model", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not download")))
    assert MD.ensure_model("gte-modernbert-base") == "/already/here"


def test_ensure_model_respects_no_download_env(monkeypatch):
    monkeypatch.setattr(MD, "is_model_present", lambda name: False)
    monkeypatch.setenv("CAIRN_NO_MODEL_DOWNLOAD", "1")
    assert MD.ensure_model("gte-modernbert-base") is None


def test_manifest_shape_is_sane():
    from cairn.models_manifest import ASSET_BASE, MODELS

    assert ASSET_BASE.startswith("https://github.com/") and ASSET_BASE.endswith("/")
    assert "gte-modernbert-base" in MODELS and "ms-marco-MiniLM-L-6-v2" in MODELS
    for name, spec in MODELS.items():
        assert spec["files"], name
        for f in spec["files"]:
            assert len(f["sha256"]) == 64, (name, f["name"])
            assert f["size"] > 0
            assert "/" not in f["asset"]  # flat asset name for a GH release
