"""
Cairn Cross-Encoder Reranker — ONNX-based passage reranking for search quality.

Provides:
- cross_encoder_score(query, passages) → list of relevance scores (or None)
- Lazy model loading with circuit breaker (3 attempts, 5-min cooldown)
- Env-var disable: CAIRN_CROSS_ENCODER=0
- Time limit per call: CAIRN_CE_BUDGET_MS (default: none; the HTTP daemon sets one)
- Precision selection: CAIRN_RERANKER_PRECISION=fp32|int8 (default: int8)
  fp32: full precision, ~2.3 GB on disk, ~2.5 GB RSS
  int8: quantized, ~571 MB on disk, ~650 MB RSS
- Auto-download on first use: CAIRN_RERANKER_AUTODOWNLOAD=1 (default).
  Set to 0 to require manual download via `python -m cairn --download-model`.

Uses cross-encoder/ms-marco-MiniLM-L-6-v2 via ONNX Runtime.
Mirrors the loading patterns from cairn.embedding.
"""

import contextlib
import io
import logging
import os
import threading
import time as _time_module
from pathlib import Path
from typing import Any

__all__ = [
    "cross_encoder_score",
    "get_reranker_model_info",
    "preload_reranker_model",
    "reset_reranker_state",
    "download_model",
]

logger = logging.getLogger("cairn.reranker")

# NumPy for vectorized operations (required by ONNX backend)
try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

# --------------------------------------------------------------------------
# Module state
# --------------------------------------------------------------------------

_RERANKER_MODEL = None  # Tuple of (tokenizer, session) when loaded

# Model selection: bge-reranker-v2-m3 is general-purpose (not web-search-specific),
# which performs better on conversational memory than MS-MARCO (P2).
# Override model with CAIRN_RERANKER_MODEL, precision with CAIRN_RERANKER_PRECISION.
_AVAILABLE_MODELS = {
    "bge-reranker-v2-m3": {
        "repo_id": "onnx-community/bge-reranker-v2-m3-ONNX",
        # int8 default (fork): fp32 is a 2.3 GB download + ~2.5 GB RSS per
        # process — unreasonable as an implicit default for a single-user
        # store. int8 is ~571 MB / ~650 MB RSS with near-par quality.
        # Set CAIRN_RERANKER_PRECISION=fp32 to opt back in.
        "default_precision": "int8",
        "precisions": {
            "fp32": {
                "dir": "~/.cache/cairn/models/bge-reranker-v2-m3-onnx",
                "files": [
                    ("onnx/model.onnx", "model.onnx"),
                    ("onnx/model.onnx_data", "model.onnx_data"),
                    ("tokenizer.json", "tokenizer.json"),
                    ("config.json", "config.json"),
                ],
            },
            "int8": {
                "dir": "~/.cache/cairn/models/bge-reranker-v2-m3-onnx-int8",
                "files": [
                    ("onnx/model_quantized.onnx", "model.onnx"),
                    ("tokenizer.json", "tokenizer.json"),
                    ("config.json", "config.json"),
                ],
            },
        },
    },
    "ms-marco-MiniLM-L-6-v2": {
        "repo_id": "cross-encoder/ms-marco-MiniLM-L-6-v2",
        "dir": "~/.cache/cairn/models/ms-marco-MiniLM-L-6-v2-onnx",
        "files": [
            ("onnx/model.onnx", "model.onnx"),
            ("tokenizer.json", "tokenizer.json"),
            ("config.json", "config.json"),
        ],
    },
}


def _resolve_model_config(model_name: str, precision: str | None = None) -> tuple[str, str, list[tuple[str, str]]]:
    """Resolve model config to (repo_id, dir, files) including precision selection."""
    model = _AVAILABLE_MODELS.get(model_name, _AVAILABLE_MODELS["ms-marco-MiniLM-L-6-v2"])

    if "precisions" in model:
        if precision is None:
            precision = os.environ.get("CAIRN_RERANKER_PRECISION", model["default_precision"])
        if precision not in model["precisions"]:
            logger.warning("Unknown precision '%s', falling back to %s", precision, model["default_precision"])
            precision = model["default_precision"]
        variant = model["precisions"][precision]
        return model["repo_id"], variant["dir"], variant["files"]

    return model["repo_id"], model["dir"], model["files"]


# The intended default reranker. Chosen by measurement in the 2026-07 model
# sweep: bge-reranker-v2-m3 added ZERO MRR over ms-marco in Cairn's pipeline at
# ~7x the latency, so ms-marco is the deliberate default, not a fallback.
INTENDED_RERANKER_MODEL = "ms-marco-MiniLM-L-6-v2"


def _resolve_reranker_model() -> tuple:
    """Resolve the reranker to run: the intended default, unless explicitly
    overridden via CAIRN_RERANKER_MODEL.

    Deliberately does NOT auto-detect by scanning disk for a "better" model.
    That silent disk-probe is exactly how Cairn ran ms-marco for months while
    everyone believed it ran bge-reranker-v2-m3: the preferred model was never
    on disk, resolution fell through with no warning, and nothing ever
    re-checked. bge-reranker-v2-m3 is now opt-in ONLY, via the env var.
    """
    env = os.environ.get("CAIRN_RERANKER_MODEL")
    if env:
        _, model_dir, _ = _resolve_model_config(env)
        return env, model_dir
    return INTENDED_RERANKER_MODEL, _AVAILABLE_MODELS[INTENDED_RERANKER_MODEL]["dir"]


_RERANKER_MODEL_NAME, _RERANKER_DEFAULT_DIR = _resolve_reranker_model()

# Circuit breaker
_FIRST_FAILURE_TIME: float = 0.0
_CIRCUIT_BREAKER_COOLDOWN_S = 300  # 5 minutes


_LOAD_LOCK = threading.Lock()  # one loader; everyone else waits for its result

# --------------------------------------------------------------------------
# Time limit
# --------------------------------------------------------------------------
# Scoring 20 passages takes ~2 CPU-seconds: 0.2 s of wall time on an idle
# machine, several seconds on one that is also running builds. A caller of the
# shared daemon would rather have the unreranked order than wait, so with
# CAIRN_CE_BUDGET_MS set a call that runs out of time returns None, the same
# answer as "no reranker". Limited calls take turns: side by side they only
# slow each other past the limit. After one runs out, limited calls skip
# reranking for a while, because the next would most likely run out too.

_PAUSE_S = 30.0
_paused_until: float = 0.0  # monotonic
_TURN = threading.Lock()
_thread_state = threading.local()


@contextlib.contextmanager
def time_limit(seconds: float | None):
    """Replace the limit of CAIRN_CE_BUDGET_MS on this thread, where one is set.

    ``None`` lifts it, for evaluation, whose scores must not depend on how busy
    the machine was. A number is for callers that have less time than a query.
    """
    previous = getattr(_thread_state, "limit", ())
    _thread_state.limit = (seconds,)
    try:
        yield
    finally:
        _thread_state.limit = previous


def _default_limit_s() -> float | None:
    try:
        budget_ms = float(os.environ.get("CAIRN_CE_BUDGET_MS", "0"))
    except ValueError:
        return None
    return budget_ms / 1000.0 if budget_ms > 0 else None


def _time_limit_s() -> float | None:
    default, own = _default_limit_s(), getattr(_thread_state, "limit", ())
    return own[0] if own and default is not None else default


def _run_session(session, feed: dict, deadline: float | None):
    """Run the model. None when *deadline* (monotonic) passes first."""
    global _paused_until
    if deadline is None:
        return session.run(None, feed)

    if not _TURN.acquire(timeout=max(0.0, deadline - _time_module.monotonic())):
        return None
    try:
        if _time_module.monotonic() < _paused_until:
            return None  # the call ahead of us ran out
        started = _time_module.monotonic()
        import onnxruntime as ort

        options = ort.RunOptions()
        stop = threading.Timer(
            max(0.0, deadline - _time_module.monotonic()), setattr, (options, "terminate", True))
        stop.daemon = True
        stop.start()
        try:
            return session.run(None, feed, options)
        except Exception:
            if not options.terminate:
                raise
            # Only a run that had the whole limit shows the machine is too busy.
            # One that waited for its turn, or whose caller had less time, does not.
            if deadline - started >= 0.9 * (_default_limit_s() or 0):
                _paused_until = _time_module.monotonic() + _PAUSE_S
                logger.warning("Cross-encoder ran out of time; not reranking for %.0f s", _PAUSE_S)
            return None
        finally:
            stop.cancel()
    finally:
        _TURN.release()


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def cross_encoder_score(
    query: str,
    passages: list[str],
    temporal_metadata: list[str] | None = None,
) -> list[float] | None:
    """Score (query, passage) pairs using a cross-encoder model.

    Args:
        query: The search query string.
        passages: List of passage strings to score against the query.
        temporal_metadata: Optional list of date strings (one per passage).
            When provided, prepended to each passage to help the reranker
            consider temporal relevance (P2 improvement).

    Returns:
        List of float scores (one per passage), or None if the model is
        unavailable (disabled via env var or failed to load) or
        CAIRN_CE_BUDGET_MS ran out.
        Returns [] for empty passages list.
    """
    if not passages:
        return []

    if os.environ.get("CAIRN_CROSS_ENCODER") == "0":
        logger.debug("Cross-encoder disabled (CAIRN_CROSS_ENCODER=0)")
        return None

    limit = _time_limit_s()
    deadline = None if limit is None else _time_module.monotonic() + limit
    if deadline is not None and _time_module.monotonic() < _paused_until:
        return None

    model = _get_reranker_model(limit)
    if model is None:
        return None

    tokenizer, session = model

    try:
        # Enrich passages with temporal metadata when available (P2)
        enriched_passages = passages
        if temporal_metadata and len(temporal_metadata) == len(passages):
            enriched_passages = [
                f"[Date: {date}] {passage}" if date else passage
                for date, passage in zip(temporal_metadata, passages)
            ]

        # Cross-encoder: encode (query, passage) pairs
        pairs = [(query, p) for p in enriched_passages]
        encoded_batch = tokenizer.encode_batch(pairs)

        ids = np.array([e.ids for e in encoded_batch], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encoded_batch], dtype=np.int64)

        feed = {"input_ids": ids, "attention_mask": attention_mask}

        # Check if the model expects token_type_ids
        input_names = {inp.name for inp in session.get_inputs()}
        if "token_type_ids" in input_names:
            token_type_ids = np.array(
                [e.type_ids for e in encoded_batch], dtype=np.int64
            )
            feed["token_type_ids"] = token_type_ids

        outputs = _run_session(session, feed, deadline)
        if outputs is None:
            return None

        # Cross-encoder output is logits — shape (batch_size, 1) or (batch_size,)
        logits = outputs[0]
        if logits.ndim == 2:
            logits = logits.squeeze(-1)

        return logits.tolist()

    except Exception as e:
        logger.warning(f"Cross-encoder scoring failed: {e}")
        return None


def get_reranker_model_info() -> dict[str, Any]:
    """Return model metadata dict with 'model_name' and 'available' keys."""
    return {
        "model_name": _RERANKER_MODEL_NAME,
        "available": _RERANKER_MODEL is not None,
    }


def preload_reranker_model() -> bool:
    """Pre-load the cross-encoder model. Returns True if loaded successfully."""
    model = _get_reranker_model()
    return model is not None


def reset_reranker_state():
    """Reset all module state for testing."""
    global _RERANKER_MODEL, _FIRST_FAILURE_TIME, _paused_until
    _RERANKER_MODEL = None
    _FIRST_FAILURE_TIME = 0.0
    _paused_until = 0.0
    if hasattr(_get_reranker_model, "_attempt_count"):
        _get_reranker_model._attempt_count = 0


def download_model(
    target_dir: str | None = None,
    model_name: str | None = None,
    precision: str | None = None,
) -> str | None:
    """Download cross-encoder model from HuggingFace Hub.

    Args:
        target_dir: Directory to download into. Defaults to model-specific dir.
        model_name: Model name from _AVAILABLE_MODELS. Defaults to current selection.
        precision: "fp32" (~2.3 GB) or "int8" (~571 MB). Defaults to
            CAIRN_RERANKER_PRECISION env var, then "fp32".

    Returns:
        Path to the model directory, or None on failure.
    """
    model_name = model_name or _RERANKER_MODEL_NAME
    repo_id, default_dir, files_to_download = _resolve_model_config(model_name, precision)

    if target_dir is None:
        target_dir = os.path.expanduser(default_dir)

    target_path = Path(target_dir)
    target_path.mkdir(parents=True, exist_ok=True)

    # Check if already downloaded (all expected files present)
    all_present = all(
        (target_path / local_name).exists()
        for _, local_name in files_to_download
    )
    if all_present:
        logger.info(f"Cross-encoder model already exists at {target_path}")
        return str(target_path)

    try:
        from huggingface_hub import hf_hub_download

        for repo_path, local_name in files_to_download:
            dest = target_path / local_name
            if dest.exists():
                continue
            logger.info(f"Downloading {repo_path} from {repo_id}...")
            downloaded = hf_hub_download(
                repo_id=repo_id,
                filename=repo_path,
                local_dir=str(target_path),
            )
            # hf_hub_download may place the file in a subdirectory;
            # move it to the expected location if needed
            downloaded_path = Path(downloaded)
            if downloaded_path != dest and downloaded_path.exists():
                import shutil
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(downloaded_path), str(dest))

        if (target_path / "model.onnx").exists():
            logger.info(f"Cross-encoder model downloaded to {target_path}")
            return str(target_path)
        else:
            # hf_hub_download may have put files in onnx/ subdir
            onnx_subdir = target_path / "onnx"
            if (onnx_subdir / "model.onnx").exists():
                import shutil
                shutil.copy2(str(onnx_subdir / "model.onnx"), str(target_path / "model.onnx"))
                # Also copy sidecar data file if present (required by bge-reranker-v2-m3)
                if (onnx_subdir / "model.onnx_data").exists():
                    shutil.copy2(str(onnx_subdir / "model.onnx_data"), str(target_path / "model.onnx_data"))
                logger.info(f"Cross-encoder model downloaded to {target_path}")
                return str(target_path)
            logger.error("model.onnx not found after download")
            return None

    except ImportError:
        logger.error("huggingface_hub not installed — cannot download model", exc_info=True)
        return None
    except Exception as e:
        logger.error(f"Failed to download cross-encoder model: {e}", exc_info=True)
        return None


# --------------------------------------------------------------------------
# Internal helpers
# --------------------------------------------------------------------------


def _get_model_dir() -> str | None:
    """Get the cross-encoder model directory, checking if model files exist."""
    model_dir = Path(os.path.expanduser(_RERANKER_DEFAULT_DIR))
    model_path = model_dir / "model.onnx"
    if model_path.exists():
        return str(model_dir)

    # Environment override
    env_dir = os.environ.get("CAIRN_CROSS_ENCODER_DIR")
    if env_dir:
        env_path = Path(env_dir) / "model.onnx"
        if env_path.exists():
            return env_dir

    return None


def _get_reranker_model(timeout: float | None = None):
    """The cross-encoder model as a (tokenizer, session) tuple, loaded on first use.

    Concurrent first callers wait for one load, for at most *timeout* seconds.
    None when it is unavailable or still loading by then.
    """
    if _RERANKER_MODEL is not None:
        return _RERANKER_MODEL
    if not _LOAD_LOCK.acquire(timeout=-1 if timeout is None else timeout):
        return None
    try:
        return _load_reranker_model()
    finally:
        _LOAD_LOCK.release()


def _load_reranker_model():
    """Load the cross-encoder model with circuit breaker. Call through
    :func:`_get_reranker_model`.

    Returns (tokenizer, session) tuple or None if unavailable.
    """
    global _RERANKER_MODEL, _FIRST_FAILURE_TIME

    if _RERANKER_MODEL is not None:
        return _RERANKER_MODEL

    # Circuit breaker: allow up to 3 load attempts before giving up
    if not hasattr(_get_reranker_model, "_attempt_count"):
        _get_reranker_model._attempt_count = 0
    if _get_reranker_model._attempt_count >= 3:
        # Time-based recovery: reset after cooldown period
        if _FIRST_FAILURE_TIME > 0 and (
            _time_module.monotonic() - _FIRST_FAILURE_TIME
        ) >= _CIRCUIT_BREAKER_COOLDOWN_S:
            _get_reranker_model._attempt_count = 0
            _FIRST_FAILURE_TIME = 0.0
            logger.info("Reranker circuit breaker cooldown expired, retrying model load")
        else:
            return None
    _get_reranker_model._attempt_count += 1
    if _get_reranker_model._attempt_count == 1:
        _FIRST_FAILURE_TIME = _time_module.monotonic()

    # Check env-var disable
    if os.environ.get("CAIRN_CROSS_ENCODER") == "0":
        logger.info("Cross-encoder disabled (CAIRN_CROSS_ENCODER=0)")
        return None

    # Check ONNX runtime availability
    try:
        import importlib.util

        if importlib.util.find_spec("onnxruntime") is None:
            logger.warning("onnxruntime not installed — cross-encoder unavailable")
            return None
    except Exception:
        return None

    # Find model directory, auto-download if missing
    model_dir = _get_model_dir()
    if model_dir is None:
        if os.environ.get("CAIRN_RERANKER_AUTODOWNLOAD", "1") == "0":
            logger.warning(
                "Cross-encoder model not found and CAIRN_RERANKER_AUTODOWNLOAD=0. "
                "Run `python -m cairn --download-model` or call cairn.reranker.download_model()."
            )
            return None
        # Prefer the verified, version-pinned downloader for models in the
        # manifest (ms-marco). It downloads from the pinned GitHub release and
        # sha256-verifies every file. bge-reranker (opt-in, not in the manifest)
        # falls back to the legacy hf_hub download path below.
        downloaded = None
        try:
            from cairn.models_manifest import MODELS as _MANIFEST

            if _RERANKER_MODEL_NAME in _MANIFEST:
                from cairn.model_download import ensure_model

                logger.warning(
                    "Cross-encoder model not found — downloading %s on first use "
                    "(verified). Set CAIRN_RERANKER_AUTODOWNLOAD=0 to disable.",
                    _RERANKER_MODEL_NAME,
                )
                d = ensure_model(_RERANKER_MODEL_NAME)
                downloaded = str(d) if d else None
        except Exception as e:
            logger.debug("Verified reranker download unavailable, using legacy path: %s", e)

        if downloaded is None:
            precision = os.environ.get("CAIRN_RERANKER_PRECISION", "fp32")
            size_hint = "~2.3 GB" if precision == "fp32" else "~571 MB"
            logger.info(
                "Cross-encoder model not found, downloading %s (%s, precision=%s). "
                "Set CAIRN_RERANKER_AUTODOWNLOAD=0 to disable auto-download.",
                _RERANKER_MODEL_NAME, size_hint, precision,
            )
            downloaded = download_model()
        if downloaded is None:
            logger.warning(
                "Cross-encoder auto-download failed. "
                "Run `python -m cairn --download-model` manually to retry."
            )
            return None
        model_dir = _get_model_dir()
        if model_dir is None:
            logger.error("Cross-encoder model still not found after download to %s", downloaded)
            return None

    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer as FastTokenizer

        tokenizer = FastTokenizer.from_file(f"{model_dir}/tokenizer.json")
        tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        tokenizer.enable_truncation(max_length=512)

        sess_opts = ort.SessionOptions()
        sess_opts.log_severity_level = 4
        sess_opts.log_verbosity_level = 0
        sess_opts.enable_cpu_mem_arena = False  # Save RAM
        # No busy-waiting: under load it doubled the time of a rerank (see embedding.py)
        sess_opts.add_session_config_entry("session.intra_op.allow_spinning", "0")

        # CPU-only: CoreML leaks memory on long-running processes
        providers = ["CPUExecutionProvider"]
        with contextlib.redirect_stderr(io.StringIO()):
            session = ort.InferenceSession(
                f"{model_dir}/model.onnx",
                sess_options=sess_opts,
                providers=providers,
            )

        _RERANKER_MODEL = (tokenizer, session)
        _get_reranker_model._attempt_count = 0
        _FIRST_FAILURE_TIME = 0.0
        # Plain load line. The old "run convert_bge_reranker.py for better
        # quality" upsell was removed: the 2026-07 sweep measured bge adding
        # zero MRR at ~7x latency, so ms-marco is the intended default, not a
        # thing to upgrade away from. Drift (running a NON-intended reranker
        # without an explicit override) is surfaced by model_health_warnings().
        logger.info("Loaded cross-encoder ONNX model (%s)", _RERANKER_MODEL_NAME)
        return _RERANKER_MODEL

    except Exception as e:
        logger.warning(
            f"Failed to load cross-encoder model (attempt {_get_reranker_model._attempt_count}): {e}"
        )
        import traceback

        logger.debug(f"Cross-encoder load traceback: {traceback.format_exc()}")
        return None
