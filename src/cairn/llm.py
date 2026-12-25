"""Cairn LLM Provider Abstraction.

Thin wrapper over LLM APIs for the optional LLM-assisted features (rollup,
distillation, query expansion). Bring a key from any major provider — set
CAIRN_LLM_PROVIDER to a name below and provide that provider's key (or the
generic CAIRN_LLM_API_KEY).

    CAIRN_LLM_PROVIDER=gemini    GEMINI_API_KEY=...
    CAIRN_LLM_PROVIDER=groq      GROQ_API_KEY=...
    CAIRN_LLM_PROVIDER=deepinfra DEEPINFRA_API_KEY=...

Native SDK providers: anthropic (default), openai. Everything else is
OpenAI-compatible and routed through the openai SDK with a baked-in base_url:
gemini, mistral, deepinfra, groq, together, fireworks, openrouter, xai, ollama
(local, no key). `openai_compat` is the manual escape hatch for anything not
listed — set CAIRN_LLM_BASE_URL + CAIRN_LLM_API_KEY.

Pick a specific model on any provider with CAIRN_LLM_MODEL_FAST /
CAIRN_LLM_MODEL_STANDARD; CAIRN_LLM_BASE_URL overrides the base URL for any
provider. The whole layer is optional — with no key, these features no-op and
Cairn's core memory works unchanged.
"""

import concurrent.futures
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger("cairn.llm")

# Singleton LLM clients — avoid TCP+TLS handshake per call
_anthropic_client = None
_openai_clients: dict[str, object] = {}  # keyed by (base_url, api_key)
_client_lock = threading.Lock()

# Token usage from the most recent completion, for callers that want it (e.g.
# the provider benchmark). The shared completion path otherwise discards
# response.usage. This only stores a small dict; nothing on the hot path reads
# it, so it adds no cost to normal operation.
_last_usage: dict = {}


# ---------------------------------------------------------------------------
# Health. A configured provider that stops answering must be LOUD: every LLM
# feature here is fail-open by design (callers get ""), which is exactly how a
# rejected key once turned enrichment, rollups and session digests into
# month-long silent no-ops. Failures are logged at WARNING (rate-limited so a
# dead provider cannot flood the log) and mirrored to $CAIRN_HOME/llm-health.json
# for `cairn doctor` and for processes that do not share the daemon's env.
# ---------------------------------------------------------------------------
_WARN_INTERVAL_S = 600.0
_health_lock = threading.Lock()
_health: dict = {}
_last_warned: dict = {}      # (provider, model, kind) -> monotonic time of last WARNING
_suppressed: dict = {}       # (provider, model, kind) -> failures since that WARNING
_last_health_write = 0.0

# Client-side rate limit (CAIRN_LLM_MAX_RPM). Free tiers cap requests per
# minute; a 50-row enrichment batch fired back-to-back loses most of its calls
# to 429s. A caller that would have to queue longer than _MAX_QUEUE_S gives up.
_pace_lock = threading.Lock()
_next_slot = 0.0
_MAX_QUEUE_S = 90.0


def _blank_health() -> dict:
    return {"status": "unknown", "consecutive_failures": 0, "total_failures": 0,
            "last_success_at": None, "last_failure_at": None, "last_error": None,
            "provider": None, "model": None}


def _health_path() -> Path:
    return Path(os.environ.get("CAIRN_HOME", str(Path.home() / ".cairn"))) / "llm-health.json"


def reset_health() -> None:
    """Forget in-memory health and pacing state. Used by tests."""
    global _next_slot, _last_health_write
    with _health_lock:
        _health.clear()
        _last_warned.clear()
        _suppressed.clear()
        _last_health_write = 0.0
    with _pace_lock:
        _next_slot = 0.0


def get_health() -> dict:
    """Current LLM health for this process ({} fields zeroed when nothing ran)."""
    with _health_lock:
        return {**_blank_health(), **_health}


def read_health_file() -> dict:
    """Health last written by ANY process (the daemon, usually). {} if none."""
    try:
        return json.loads(_health_path().read_text())
    except (OSError, ValueError):
        return {}


def _write_health_locked(force: bool = False) -> None:
    global _last_health_write
    now = time.monotonic()
    if not force and now - _last_health_write < 60.0:
        return
    _last_health_write = now
    try:
        path = _health_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({**_blank_health(), **_health}, indent=1))
        os.replace(tmp, path)
    except OSError as e:
        logger.debug("could not write llm-health.json: %s", e)


def _redact(text: str, provider: str) -> str:
    key = _get_api_key(provider)
    if key and len(key) >= 8:
        text = text.replace(key, "<redacted>")
    return " ".join(text.split())[:300]


def _record_success(provider: str, model: str) -> None:
    with _health_lock:
        was_failing = _health.get("status") == "failing"
        failures = _health.get("consecutive_failures", 0)
        _health.update({
            "status": "ok", "consecutive_failures": 0, "provider": provider, "model": model,
            "last_success_at": datetime.now(timezone.utc).isoformat(),
        })
        _health.setdefault("total_failures", 0)
        first = _last_health_write == 0.0  # nothing on disk from this process yet
        if was_failing:
            _last_warned.clear()
            _suppressed.clear()
        _write_health_locked(force=was_failing or first)
    if was_failing:
        logger.warning("LLM recovered (%s, %s) after %d failed call(s)", provider, model, failures)


def _record_failure(provider: str, model: str, kind: str, detail: str) -> None:
    detail = _redact(detail, provider)
    signature = (provider, model, kind)
    now = time.monotonic()
    with _health_lock:
        was_ok = _health.get("status") != "failing"
        _health.update({
            "status": "failing", "provider": provider, "model": model,
            "consecutive_failures": _health.get("consecutive_failures", 0) + 1,
            "total_failures": _health.get("total_failures", 0) + 1,
            "last_failure_at": datetime.now(timezone.utc).isoformat(),
            "last_error": f"{kind}: {detail}" if detail else kind,
        })
        failures = _health["consecutive_failures"]
        last = _last_warned.get(signature)
        should_warn = last is None or now - last >= _WARN_INTERVAL_S
        if should_warn:
            suppressed = _suppressed.pop(signature, 0)
            _last_warned[signature] = now
        else:
            _suppressed[signature] = _suppressed.get(signature, 0) + 1
        _write_health_locked(force=was_ok)
    if should_warn:
        more = f" (+{suppressed} similar since last report)" if suppressed else ""
        logger.warning(
            "LLM call failed (provider=%s model=%s, %d consecutive): %s: %s%s — "
            "LLM-backed features (enrichment, rollup, session digests) are not running",
            provider, model, failures, kind, detail, more,
        )


def is_configured() -> bool:
    """True when a provider is selected AND usable (has a key, or needs none).

    False is the documented keyless mode: LLM features no-op quietly. True
    means a failed call is a real fault that callers should not paper over.
    """
    provider = os.environ.get("CAIRN_LLM_PROVIDER", "anthropic")
    return provider in _PROVIDERS and bool(_get_api_key(provider))


def _pace() -> bool:
    """Wait for this call's slot under CAIRN_LLM_MAX_RPM. False = queue too long."""
    global _next_slot
    try:
        rpm = float(os.environ.get("CAIRN_LLM_MAX_RPM", "0") or 0)
    except ValueError:
        rpm = 0.0
    if rpm <= 0:
        return True
    interval = 60.0 / rpm
    with _pace_lock:
        now = time.monotonic()
        wait = max(0.0, _next_slot - now)
        if wait > _MAX_QUEUE_S:
            return False
        _next_slot = max(now, _next_slot) + interval
    if wait > 0:
        time.sleep(wait)
    return True


def get_last_usage() -> dict:
    """Return {input_tokens, output_tokens, model} from the last completion, or {}."""
    return dict(_last_usage)


def reset_usage() -> None:
    _last_usage.clear()


def reset_clients():
    """Reset all singleton LLM clients. Used by tests."""
    global _anthropic_client
    with _client_lock:
        _anthropic_client = None
        _openai_clients.clear()

# Provider registry. `sdk` selects the client; OpenAI-compatible providers carry
# a base_url. Default model tiers are sensible starting points — override any of
# them with CAIRN_LLM_MODEL_FAST / CAIRN_LLM_MODEL_STANDARD (model IDs move fast).
_PROVIDERS: dict[str, dict] = {
    "anthropic": {"sdk": "anthropic", "key_env": "ANTHROPIC_API_KEY",
                  "fast": "claude-haiku-4-5-20251001", "standard": "claude-sonnet-4-6"},
    "openai": {"sdk": "openai", "key_env": "OPENAI_API_KEY", "base_url": None,
               "fast": "gpt-4o-mini", "standard": "gpt-4o"},
    "gemini": {"sdk": "openai", "key_env": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               # Decision models live on their own endpoint (see llm_decide).
               "decisions_url": "https://generativelanguage.googleapis.com/v1beta/decisions",
               # flash-lite is the measured fit for Cairn's terse LLM jobs: on the
               # 2026-11 bench 3.5-flash-lite graded 60 gold pairs at 0.65 accuracy /
               # 0.38 MAE (2.5-flash-lite: 0.68 / 0.37) and returned valid output on
               # 15/15 enrichments, the session digest and the rollup. The 2.5 models
               # are retired for new keys; 3.8-flash is Google's named successor to
               # 2.5-flash. Free-tier keys allow 15 req/min on flash-lite (set
               # CAIRN_LLM_MAX_RPM) and only 20 req/day on full flash.
               "fast": "gemini-3.5-flash-lite", "standard": "gemini-3.8-flash"},
    "mistral": {"sdk": "openai", "key_env": "MISTRAL_API_KEY",
                "base_url": "https://api.mistral.ai/v1",
                "fast": "mistral-small-latest", "standard": "mistral-large-latest"},
    "deepinfra": {"sdk": "openai", "key_env": "DEEPINFRA_API_KEY",
                  "base_url": "https://api.deepinfra.com/v1/openai",
                  "fast": "meta-llama/Meta-Llama-3.1-8B-Instruct",
                  "standard": "meta-llama/Llama-3.3-70B-Instruct"},
    "groq": {"sdk": "openai", "key_env": "GROQ_API_KEY",
             "base_url": "https://api.groq.com/openai/v1",
             "fast": "llama-3.1-8b-instant", "standard": "llama-3.3-70b-versatile"},
    "together": {"sdk": "openai", "key_env": "TOGETHER_API_KEY",
                 "base_url": "https://api.together.xyz/v1",
                 "fast": "meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo",
                 "standard": "meta-llama/Llama-3.3-70B-Instruct-Turbo"},
    "fireworks": {"sdk": "openai", "key_env": "FIREWORKS_API_KEY",
                  "base_url": "https://api.fireworks.ai/inference/v1",
                  "fast": "accounts/fireworks/models/llama-v3p1-8b-instruct",
                  "standard": "accounts/fireworks/models/llama-v3p3-70b-instruct"},
    "openrouter": {"sdk": "openai", "key_env": "OPENROUTER_API_KEY",
                   "base_url": "https://openrouter.ai/api/v1",
                   "fast": "openai/gpt-4o-mini", "standard": "openai/gpt-4o"},
    "xai": {"sdk": "openai", "key_env": "XAI_API_KEY",
            "base_url": "https://api.x.ai/v1",
            "fast": "grok-3-mini", "standard": "grok-3"},
    "ollama": {"sdk": "openai", "key_env": None,  # local server, no key
               "base_url": "http://localhost:11434/v1",
               "fast": "llama3.2", "standard": "llama3.1:70b"},
    # Manual escape hatch: point at any OpenAI-compatible endpoint.
    "openai_compat": {"sdk": "openai", "key_env": "CAIRN_LLM_API_KEY", "base_url": None,
                      "fast": "default", "standard": "default"},
}


def get_model_map() -> dict[str, dict[str, str]]:
    """Return the provider -> model tier mapping (public API)."""
    return {name: {"fast": s.get("fast", ""), "standard": s.get("standard", "")}
            for name, s in _PROVIDERS.items()}


def list_providers() -> list[str]:
    """Names of all known providers."""
    return list(_PROVIDERS)


def _get_api_key(provider: str) -> str:
    """Resolve the API key for a provider.

    Natives (anthropic/openai) use only their own key env. openai_compat uses
    CAIRN_LLM_API_KEY (default 'none'). The named OpenAI-compatible providers
    use their own key env(s), then fall back to the generic CAIRN_LLM_API_KEY,
    so a single key var works for any of them. key_env may be a tuple to accept
    aliases (e.g. gemini honors GEMINI_API_KEY or GOOGLE_API_KEY). Keyless local
    servers (ollama) get a harmless placeholder.
    """
    if provider == "openai_compat":
        return os.environ.get("CAIRN_LLM_API_KEY", "none")
    spec = _PROVIDERS.get(provider)
    if not spec:
        return ""
    key_env = spec.get("key_env")
    envs = [key_env] if isinstance(key_env, str) else list(key_env or ())
    for e in envs:
        key = os.environ.get(e, "")
        if key:
            return key
    if provider in ("anthropic", "openai"):
        return ""  # natives: no generic fallback (preserves explicit behavior)
    generic = os.environ.get("CAIRN_LLM_API_KEY", "")
    if generic:
        return generic
    return "ollama" if key_env is None else ""


def _get_anthropic_client(api_key: str, timeout: float = 30.0):
    """Get or create a singleton Anthropic client.

    Re-creates the client if the API key changes (e.g., in tests).
    """
    global _anthropic_client
    if _anthropic_client is not None:
        # Check if key changed (test isolation)
        cached_key = getattr(_anthropic_client, "_cairn_api_key", None)
        if cached_key == api_key:
            return _anthropic_client
    with _client_lock:
        if _anthropic_client is not None:
            cached_key = getattr(_anthropic_client, "_cairn_api_key", None)
            if cached_key == api_key:
                return _anthropic_client
        import anthropic

        # Use a generous default timeout for the client; per-call timeouts
        # are enforced via concurrent.futures in llm_complete().
        client = anthropic.Anthropic(api_key=api_key, timeout=timeout)
        client._cairn_api_key = api_key  # Track for invalidation
        _anthropic_client = client
        return _anthropic_client


def _complete_anthropic(
    prompt: str, system: str, *, model: str, max_tokens: int,
    temperature: float, timeout: float,
) -> str:
    """Complete via Anthropic SDK."""
    api_key = _get_api_key("anthropic")
    if not api_key:
        return ""

    client = _get_anthropic_client(api_key, timeout=timeout)
    if client is None:
        return ""

    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        _last_usage.update({
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "model": model,
        })
    except Exception:
        pass
    return response.content[0].text


def _complete_openai(
    prompt: str, system: str, *, model: str, max_tokens: int,
    temperature: float, timeout: float, base_url: str | None = None,
    api_key: str | None = None, reasoning_effort: str = "",
) -> str:
    """Complete via OpenAI SDK (also used for openai_compat)."""
    import openai

    key = api_key or _get_api_key("openai")
    if not key:
        return ""

    # Reuse cached client when possible
    cache_key = (base_url or "", key)
    with _client_lock:
        client = _openai_clients.get(cache_key)
        if client is None:
            kwargs: dict = {"api_key": key, "timeout": max(timeout, 10.0)}
            if base_url:
                kwargs["base_url"] = base_url
            client = openai.OpenAI(**kwargs)
            _openai_clients[cache_key] = client

    response = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
    )
    try:
        _last_usage.update({
            "input_tokens": response.usage.prompt_tokens,
            "output_tokens": response.usage.completion_tokens,
            "model": model,
        })
    except Exception:
        pass
    return response.choices[0].message.content or ""


def llm_complete(
    prompt: str,
    system: str,
    *,
    max_tokens: int = 512,
    temperature: float = 0.0,
    timeout: float = 5.0,
    model_tier: str = "fast",
    model: str = "",
    reasoning_effort: str = "",
) -> str:
    """Send a prompt to the configured LLM provider. Returns text response.

    Args:
        prompt: User message content.
        system: System prompt.
        max_tokens: Maximum tokens in response.
        temperature: Sampling temperature (0.0 = deterministic).
        timeout: Request timeout in seconds.
        model_tier: "fast" (cheap/quick) or "standard" (capable).
        model: Use this model of the provider instead of the tier's.
        reasoning_effort: Sent to OpenAI-compatible providers when set. Leave it
            empty for a model that does not reason; such models refuse it.

    Returns:
        Response text, or empty string on any failure.
    """
    provider = os.environ.get("CAIRN_LLM_PROVIDER", "anthropic")

    spec = _PROVIDERS.get(provider)
    if not spec:
        logger.warning("Unknown LLM provider: %s (known: %s)", provider, ", ".join(_PROVIDERS))
        return ""

    # Model: registry default for the tier, overridable per tier via env for
    # ANY provider. Resolved at call time (no stale import-snapshot).
    override_env = "CAIRN_LLM_MODEL_STANDARD" if model_tier == "standard" else "CAIRN_LLM_MODEL_FAST"
    model = model or os.environ.get(override_env) or spec.get(model_tier) or spec.get("fast", "")

    def _do_complete() -> str:
        if spec["sdk"] == "anthropic":
            return _complete_anthropic(
                prompt, system, model=model, max_tokens=max_tokens,
                temperature=temperature, timeout=timeout,
            )
        # All OpenAI-compatible providers: base_url from the registry, but
        # CAIRN_LLM_BASE_URL overrides it (and supplies openai_compat's).
        base_url = os.environ.get("CAIRN_LLM_BASE_URL") or spec.get("base_url")
        return _complete_openai(
            prompt, system, model=model, max_tokens=max_tokens,
            temperature=temperature, timeout=timeout,
            base_url=base_url or None, api_key=_get_api_key(provider),
            reasoning_effort=reasoning_effort,
        )

    # Keyless install: the documented way to run without LLM features. Not a fault.
    if not _get_api_key(provider):
        return ""

    if not _pace():
        _record_failure(provider, model, "local rate limit",
                        f"more than {_MAX_QUEUE_S:.0f}s of calls queued under CAIRN_LLM_MAX_RPM")
        return ""

    # Hard timeout wrapper: ensures we never block longer than timeout,
    # even if the SDK's own timeout handling is slow or broken.
    # NOTE: Don't use `with ThreadPoolExecutor() as ex:` — __exit__ waits
    # for all threads to finish, defeating the timeout.
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(_do_complete)
        text = future.result(timeout=timeout + 0.5)
    except concurrent.futures.TimeoutError:
        _record_failure(provider, model, "timeout", f"no response within {timeout:.0f}s")
        return ""
    except Exception as e:
        _record_failure(provider, model, type(e).__name__, str(e))
        return ""
    finally:
        executor.shutdown(wait=False)

    if not (text or "").strip():
        # Reasoning models can spend the whole max_tokens budget on hidden
        # reasoning and return no text at all.
        _record_failure(provider, model, "empty completion",
                        f"no text returned (max_tokens={max_tokens})")
        return ""
    _record_success(provider, model)
    return text


def claude_complete(
    prompt: str,
    system: str = "You are a helpful assistant providing a second opinion on technical problems.",
    *,
    model: str | None = None,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    timeout: float = 120.0,
) -> str:
    """Consult Claude for a second opinion. Always calls Anthropic regardless of CAIRN_LLM_PROVIDER.

    Returns response text, or empty string on any failure.
    """
    resolved_model = model or os.environ.get("CAIRN_CLAUDE_MODEL", "claude-sonnet-4-6")
    try:
        return _complete_anthropic(
            prompt, system, model=resolved_model, max_tokens=max_tokens,
            temperature=temperature, timeout=timeout,
        )
    except Exception as e:
        logger.debug("Claude consultation failed (%s): %s", resolved_model, e)
        return ""


def gpt_complete(
    prompt: str,
    system: str = "You are a helpful assistant providing a second opinion on technical problems.",
    *,
    model: str | None = None,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    timeout: float = 120.0,
) -> str:
    """Consult GPT for a second opinion. Always calls OpenAI regardless of CAIRN_LLM_PROVIDER.

    Returns response text, or empty string on any failure.
    """
    resolved_model = model or os.environ.get("CAIRN_GPT_MODEL", "gpt-4o")
    try:
        return _complete_openai(
            prompt, system, model=resolved_model, max_tokens=max_tokens,
            temperature=temperature, timeout=timeout,
        )
    except Exception as e:
        logger.debug("GPT consultation failed (%s): %s", resolved_model, e)
        return ""


# ---------------------------------------------------------------------------
# Decision models. A decision model does not write text: it reads an input and
# answers a typed question with a probability for each option. For grading —
# "how relevant is this memory to this query, 0-3" — that buys three things a
# text model asked to "respond with a single digit" cannot give:
#
#   * the same answer every time (on 60 hand-labelled pairs gemini-3.5-flash-lite
#     changed its own grade on 12% of them between two runs; gemini-decision-1
#     on none),
#   * a confidence that means something (at >= 0.8 it was right on 16 of 16),
#   * no parsing, and no reasoning budget to run out of.
#
# Accuracy against the hand labels was the same within noise (0.65 vs 0.68),
# at roughly a third of the cost and under half the latency.
#
# Opt-in: name a model in CAIRN_LLM_MODEL_DECISION or config.json
# {"llm": {"decision_model": "gemini-decision-1"}}. Only the probe-set judge
# uses it; nothing on a write or query path calls a decision model.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Decision:
    """A decision model's answer to one scored question."""
    score: float                       # expected position on the criteria scale
    grade: int                         # the most probable option (index into criteria)
    confidence: float                  # that option's probability
    probabilities: Dict[int, float]    # option index -> probability


def decision_model() -> str:
    """The configured decision model, or "" when decision judging is off.

    ``CAIRN_LLM_MODEL_DECISION`` wins when set — including set to the empty
    string, which switches a config-file default off (the provider benchmark
    uses that to force the text judge). Otherwise config.json's
    ``llm.decision_model``.
    """
    if "CAIRN_LLM_MODEL_DECISION" in os.environ:
        return os.environ["CAIRN_LLM_MODEL_DECISION"].strip()
    try:
        home = Path(os.environ.get("CAIRN_HOME", str(Path.home() / ".cairn")))
        section = (json.loads((home / "config.json").read_text()) or {}).get("llm") or {}
        return str(section.get("decision_model") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""


def llm_decide(
    input_text: str,
    instructions: str,
    criteria: List[str],
    *,
    timeout: float = 15.0,
) -> Optional[Decision]:
    """Ask the configured decision model one scored question about *input_text*.

    *criteria* are the options, lowest first; the answer is a position on that
    scale. Returns None when no decision model is configured, the provider has
    no decisions endpoint, there is no key, or the call fails. A failed call
    is recorded like any other LLM failure (WARNING + llm-health.json).
    """
    provider = os.environ.get("CAIRN_LLM_PROVIDER", "anthropic")
    spec = _PROVIDERS.get(provider) or {}
    model = decision_model()
    url = os.environ.get("CAIRN_LLM_DECISIONS_URL") or spec.get("decisions_url")
    api_key = _get_api_key(provider) if provider in _PROVIDERS else ""
    if not (model and url and api_key):
        return None

    if not _pace():
        _record_failure(provider, model, "local rate limit",
                        f"more than {_MAX_QUEUE_S:.0f}s of calls queued under CAIRN_LLM_MAX_RPM")
        return None

    body = {
        "model": model if model.startswith("models/") else f"models/{model}",
        "input": input_text,
        "questions": {"q": {"type": "score", "instructions": instructions, "criteria": list(criteria)}},
    }
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8", "replace")).get("error", {}).get("message", "")
        except Exception:
            detail = ""
        _record_failure(provider, model, f"HTTP {e.code}", detail or str(e.reason))
        return None
    except Exception as e:
        _record_failure(provider, model, type(e).__name__, str(e))
        return None

    try:
        answer = payload["answers"]["q"]
        probabilities = {int(option): float(p) for option, p in answer["probabilities"].items()}
        grade = max(sorted(probabilities), key=lambda option: probabilities[option])
        decision = Decision(
            score=float(answer.get("score", grade)),
            grade=grade,
            confidence=float(answer.get("confidence", probabilities[grade])),
            probabilities=probabilities,
        )
    except (KeyError, TypeError, ValueError) as e:
        _record_failure(provider, model, "malformed decision", f"{type(e).__name__}: {e}")
        return None

    try:
        _last_usage.update({
            "input_tokens": (payload.get("usage") or {}).get("total_input_tokens"),
            "output_tokens": 0,
            "model": model,
        })
    except Exception:
        pass
    _record_success(provider, model)
    return decision
