"""NVIDIA NIM LLM provider for ContractLens.

Failures are surfaced, not hidden: `generate` raises LLMUnavailableError and
callers decide how to degrade (the answer generator marks such answers
`answer_mode="fallback"`, and the fallback rate is exported as a metric).
The previous version silently switched to the offline extractive provider on any
error, which hid a retired model (HTTP 410) for weeks.

Environment:
- NVIDIA_API_KEY             required
- NVIDIA_MODEL_NAME          default: nvidia/nemotron-3.5-super-vl-120b-a12b
- NVIDIA_TIMEOUT_SECONDS     default 45
- NVIDIA_MAX_TOKENS          default 1500
- NVIDIA_MAX_ATTEMPTS        default 3 (tries per call; see src/rag/resilience.py)

OpenRouterProvider (below) is the same client pointed at OpenRouter's
OpenAI-compatible API, with OPENROUTER_* settings and its own circuit breaker.
"""

from __future__ import annotations

import http.client
import json
import logging
import os

from src.env import env, env_float, env_int
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from src.rag import draft, resilience
from src.rag.generator import BaseLLMProvider, LLMUnavailableError

logger = logging.getLogger("contractlens.nvidia")

DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
BASE_URL = "https://integrate.api.nvidia.com/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def _metrics():
    try:
        from src.api.observability import metrics
        return metrics
    except Exception:  # observability is optional for offline tools/tests
        return None


def extract_json_object(text: str, required_key: Optional[str] = None) -> Optional[str]:
    """Return the first balanced JSON object in `text` (optionally containing `required_key`)."""
    cleaned = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    start = cleaned.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(cleaned)):
            c = cleaned[i]
            if esc:
                esc = False
                continue
            if c == "\\":
                esc = True
                continue
            if c == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    candidate = cleaned[start:i + 1]
                    try:
                        parsed = json.loads(candidate)
                        if isinstance(parsed, dict) and (required_key is None or required_key in parsed):
                            return candidate
                    except json.JSONDecodeError:
                        pass
                    break
        start = cleaned.find("{", start + 1)
    return None


class NvidiaNIMProvider(BaseLLMProvider):
    """Chat-completions client for NVIDIA NIM with retries and telemetry."""

    DEFAULT_MODEL = DEFAULT_MODEL
    ENDPOINT_URL = f"{BASE_URL}/chat/completions"
    MODELS_URL = f"{BASE_URL}/models"
    ENV_PREFIX = "NVIDIA"
    LABEL = "nvidia"
    DEFAULT_FALLBACKS: tuple = (DEFAULT_MODEL,)
    # How to ask for an answer without hidden reasoning on this API.
    # No hidden reasoning by default. On 81 questions about unseen contracts it made answers
    # 3-4 times slower (median 26-27 s against 7-9 s) and they were no better: 67 correct
    # and 7 declined with it, 71 and 0 without (2026-12-22, README "Quality").
    # NVIDIA_THINKING=on brings it back.
    DEFAULT_THINKING = "off"
    THINK_KEY = "chat_template_kwargs"
    THINK_OFF: Dict[str, Any] = {"enable_thinking": False}

    _model_check_lock = threading.Lock()
    _model_check: Dict[str, Any] = {}

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        max_tokens: Optional[int] = None,
        fallback_provider: Optional[BaseLLMProvider] = None,  # accepted for backward compatibility; unused
    ):
        p = self.ENV_PREFIX
        self.breaker = self._breaker()
        self._served = threading.local()  # the model that wrote this thread's last answer
        self.api_key = api_key or os.environ.get(f"{p}_API_KEY", "")
        self.model_name = model_name or os.environ.get(f"{p}_MODEL_NAME") or self.DEFAULT_MODEL
        # Providers retire models with little notice. If the configured model is gone,
        # the next listed model takes over; the switch is logged, counted and shown in
        # /api/health, so it is never silent.
        self.configured_model = self.model_name
        listed = os.environ.get(f"{p}_FALLBACK_MODELS")
        candidates = listed.split(",") if listed is not None else list(self.DEFAULT_FALLBACKS)
        self.fallback_models = [c.strip() for c in candidates if c.strip() and c.strip() != self.model_name]
        # NVIDIA_THINKING=off sends chat_template_kwargs.enable_thinking=false: the model
        # answers without hidden reasoning (several times faster; measure accuracy first).
        self.thinking = env(f"{p}_THINKING", self.DEFAULT_THINKING).lower() not in ("off", "false", "0", "no")
        self._kwargs_rejected = False
        self.failover_reason: Optional[str] = None
        self._switch_lock = threading.Lock()
        self.timeout_seconds = float(timeout_seconds or env_float(f"{p}_TIMEOUT_SECONDS", 45.0))
        self.max_tokens = int(max_tokens or env_int(f"{p}_MAX_TOKENS", 1500))
        self.max_retries = max(1, max_retries if max_retries is not None else env_int(f"{p}_MAX_ATTEMPTS", 3))

    @staticmethod
    def _breaker() -> resilience.CircuitBreaker:
        return resilience.chat_breaker

    @property
    def name(self) -> str:
        served = getattr(self._served, "model", None)
        return f"{self.LABEL}:{served or self.model_name}"

    def _extend_payload(self, payload: Dict[str, Any]) -> None:
        """Provider-specific request fields (none for NVIDIA)."""

    def _fail_over(self, failed_model: str, reason: str, offered: Optional[set] = None) -> bool:
        """Switch to the next fallback model. Returns False when none is left."""
        with self._switch_lock:
            if self.model_name != failed_model:
                return True  # another request already switched
            for candidate in self.fallback_models:
                if offered is not None and candidate not in offered:
                    continue
                self.fallback_models = [c for c in self.fallback_models if c != candidate]
                self.model_name = candidate
                self.failover_reason = f"{failed_model}: {reason}"
                logger.error("LLM model '%s' is unavailable (%s); now using fallback model '%s'. "
                             "Update %s_MODEL_NAME.", failed_model, reason, candidate, self.ENV_PREFIX)
                m = _metrics()
                if m:
                    m.record_event("llm_model_failover")
                return True
            return False

    def _post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        req = urllib.request.Request(
            self.ENDPOINT_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        limit = timeout or self.timeout_seconds
        end = time.monotonic() + limit
        with urllib.request.urlopen(req, timeout=limit) as resp:
            # The socket timeout restarts with every byte; this is the limit for the whole reply.
            if not isinstance(resp, http.client.HTTPResponse):
                return json.loads(resp.read().decode("utf-8"))
            parts = []
            while piece := resp.read1(65536):
                parts.append(piece)
                if time.monotonic() > end:
                    raise TimeoutError("the reply took too long")
            return json.loads(b"".join(parts).decode("utf-8"))

    def _post_stream(self, payload: Dict[str, Any], timeout: float, writer: Any) -> Dict[str, Any]:
        """The same request with the reply arriving piece by piece; returns the same body.

        `timeout` limits the wait for the first words. Once text is arriving the model is
        not stalled, so the reply may take the provider's full time limit."""
        req = urllib.request.Request(
            self.ENDPOINT_URL,
            data=json.dumps({**payload, "stream": True, "stream_options": {"include_usage": True}}).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                     "Accept": "text/event-stream"},
            method="POST",
        )
        start = time.monotonic()
        end = start + timeout
        parts: List[str] = []
        body: Dict[str, Any] = {}
        finish = None
        finished = False
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for line in resp:
                if resilience.cancelled():
                    raise resilience.DeadlineExceeded("the visitor stopped the question")
                if time.monotonic() > end:
                    raise TimeoutError("the reply took too long")
                line = line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    finished = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise RuntimeError(f"stream error: {str(event['error'])[:200]}")
                body["model"] = event.get("model") or body.get("model")
                body["usage"] = event.get("usage") or body.get("usage")
                choice = (event.get("choices") or [{}])[0]
                finish = choice.get("finish_reason") or finish
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    if not parts:
                        end = max(end, start + resilience.call_timeout(self.timeout_seconds))
                    parts.append(piece)
                    writer.feed(piece)
        if not (finished or finish):
            raise ConnectionError("the reply stopped before it was complete")
        body["choices"] = [{"message": {"content": "".join(parts)}, "finish_reason": finish}]
        return body

    def generate(self, system_prompt: str, user_prompt: str, purpose: str = "answer",
                 thinking: Optional[bool] = None, max_seconds: Optional[float] = None) -> str:
        """One chat completion, returned as text.

        `thinking=False` asks for an answer without hidden reasoning for this call only
        (used for short checks such as the answer judge). Raises LLMUnavailableError when
        no answer could be had within the attempts, the circuit breaker or the request's
        time budget (see src/rag/resilience.py).
        """
        if not self.api_key:
            raise LLMUnavailableError(f"{self.ENV_PREFIX}_API_KEY is not configured.")

        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": system_prompt + "\n\nOutput ONLY one valid JSON object. Your first character must be '{'."},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "max_tokens": self.max_tokens,
        }
        # Reports, registers and other formats are long: give them room at once instead of
        # cutting them off at the limit and writing them a second time.
        if "ANSWER FORMAT" in user_prompt:
            payload["max_tokens"] = self.max_tokens * 2
        token_ceiling = max(self.max_tokens * 2, payload["max_tokens"] * 3 // 2)
        self._extend_payload(payload)
        self._served.model = None
        use_thinking = self.thinking if thinking is None else (thinking and self.thinking)
        if not use_thinking and not self._kwargs_rejected:
            payload[self.THINK_KEY] = dict(self.THINK_OFF)
        m = _metrics()
        last_error = "unknown error"
        attempt = 0
        while attempt < self.max_retries:
            attempt += 1
            payload["model"] = self.model_name
            try:
                self.breaker.before_call()
                try:
                    timeout = resilience.call_timeout(min(self.timeout_seconds, max_seconds or self.timeout_seconds))
                except resilience.DeadlineExceeded:
                    self.breaker.release_trial()
                    raise
            except (resilience.CircuitOpenError, resilience.DeadlineExceeded) as ex:
                if m:
                    m.record_llm_call(purpose, self.model_name, "skipped", 0.0, error=str(ex))
                raise LLMUnavailableError(str(ex)) from ex
            t0 = time.perf_counter()
            retry_after: Optional[float] = None
            try:
                writer = draft.writer() if purpose == "answer" else None
                body = self._post_stream(payload, timeout, writer) if writer else self._post(payload, timeout=timeout)
                self.breaker.record_success()
                elapsed = time.perf_counter() - t0
                usage = body.get("usage") or {}
                self._served.model = body.get("model") or payload["model"]
                msg = ((body.get("choices") or [{}])[0].get("message") or {})
                content = (msg.get("content") or "").strip()
                if m:
                    m.record_llm_call(purpose, self.model_name, "ok" if content else "empty", elapsed,
                                      int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
                finish = (body.get("choices") or [{}])[0].get("finish_reason")
                if content and finish == "length" and payload["max_tokens"] < token_ceiling:
                    # The answer was cut off at the token limit: ask again with more room
                    # once, rather than return half a sentence.
                    payload["max_tokens"] = token_ceiling
                    attempt -= 1
                    continue
                if content:
                    return content
                # The model used its whole budget on hidden reasoning and wrote no answer.
                # Its reasoning text is not an answer and must never be shown as one.
                # Ask once more with reasoning switched off, which always leaves room
                # for the answer; doubling the budget did not (3000 tokens of reasoning
                # were observed on a 1500-token budget).
                last_error = "model returned reasoning but no answer text"
                if self.THINK_KEY not in payload and not self._kwargs_rejected:
                    payload[self.THINK_KEY] = dict(self.THINK_OFF)
                    attempt -= 1
                    continue
                break
            except urllib.error.HTTPError as he:
                elapsed = time.perf_counter() - t0
                detail = he.read().decode("utf-8", errors="ignore")[:300]
                last_error = f"HTTP {he.code}: {detail}"
                if m:
                    m.record_llm_call(purpose, self.model_name, f"http_{he.code}", elapsed, error=last_error)
                if he.code not in resilience.RETRYABLE_STATUS:
                    self.breaker.record_success()  # the service itself answered
                logger.warning("%s %s (attempt %d/%d, model %s)", self.LABEL, last_error, attempt, self.max_retries, self.model_name)
                if he.code in (404, 410):  # model retired or unknown: try the next one now
                    if self._fail_over(payload["model"], f"HTTP {he.code}"):
                        attempt = 0
                        continue
                    break
                if he.code == 400 and self.THINK_KEY in payload and not self._kwargs_rejected:
                    # This model does not accept the reasoning switch: send without it.
                    self._kwargs_rejected = True
                    self.thinking = True
                    payload.pop(self.THINK_KEY)
                    attempt -= 1
                    continue
                if he.code not in resilience.RETRYABLE_STATUS:
                    break  # a request problem (bad key, bad input): retrying will not help
                self.breaker.record_failure()
                retry_after = resilience.parse_retry_after(he.headers.get("Retry-After") if he.headers else None)
            except resilience.DeadlineExceeded as ex:  # stopped by the visitor, or no time left
                self.breaker.release_trial()  # says nothing about the service
                if m:
                    m.record_llm_call(purpose, self.model_name, "skipped", time.perf_counter() - t0, error=str(ex))
                raise LLMUnavailableError(str(ex)) from ex
            except Exception as ex:  # timeouts, connection resets
                elapsed = time.perf_counter() - t0
                last_error = f"{type(ex).__name__}: {ex}"
                self.breaker.record_failure()
                if m:
                    m.record_llm_call(purpose, self.model_name, "error", elapsed, error=last_error)
                logger.warning("%s call failed (attempt %d/%d): %s", self.LABEL, attempt, self.max_retries, last_error)
            if attempt >= self.max_retries:
                break
            if not resilience.sleep_within_budget(resilience.backoff_delay(attempt, retry_after)):
                last_error += " (no time left in the request budget to retry)"
                break
        raise LLMUnavailableError(last_error)

    def check_model(self, ttl_seconds: float = 600.0) -> Dict[str, Any]:
        """Verify the configured model is listed by the endpoint (cached)."""
        now = time.time()
        with self._model_check_lock:
            cached = self._model_check.get(self.model_name)
            if cached and now - cached["checked_at"] < ttl_seconds:
                return cached
        result: Dict[str, Any] = {"model": self.model_name, "checked_at": now}
        if not self.api_key:
            result.update(available=False, reason=f"{self.ENV_PREFIX}_API_KEY not configured")
        else:
            try:
                req = urllib.request.Request(self.MODELS_URL, headers={"Authorization": f"Bearer {self.api_key}"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    ids = {d.get("id") for d in json.loads(resp.read().decode("utf-8")).get("data", [])}
                if self.model_name not in ids:
                    self._fail_over(self.model_name, "not offered by endpoint", offered=ids)
                    result["model"] = self.model_name
                result.update(available=self.model_name in ids,
                              reason=None if self.model_name in ids else "model not offered by endpoint (retired or misspelled)")
            except Exception as ex:
                result.update(available=None, reason=f"could not check: {type(ex).__name__}")
        result.update(configured_model=self.configured_model,
                      failover=self.model_name != self.configured_model,
                      failover_reason=self.failover_reason)
        with self._model_check_lock:
            self._model_check[result["model"]] = result
        return result


class OpenRouterProvider(NvidiaNIMProvider):
    """The same client on OpenRouter (https://openrouter.ai/api/v1), used as the backup
    when NVIDIA's chat API fails. Free models (ids ending ":free") allow 20 requests a
    minute and 50 a day on an account that has not bought credits, so it is meant for
    outages, not as the main provider of a public demo.

    Environment: OPENROUTER_API_KEY, OPENROUTER_MODEL_NAME (default: the free version
    of the NVIDIA model), OPENROUTER_FALLBACK_MODELS, OPENROUTER_THINKING,
    OPENROUTER_TIMEOUT_SECONDS, OPENROUTER_MAX_TOKENS, OPENROUTER_MAX_ATTEMPTS.
    """

    DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
    ENDPOINT_URL = f"{OPENROUTER_BASE_URL}/chat/completions"
    MODELS_URL = f"{OPENROUTER_BASE_URL}/models"
    ENV_PREFIX = "OPENROUTER"
    LABEL = "openrouter"
    # Tried by OpenRouter itself, in this order, when the model before is down or
    # rate-limited (the "models" request field). Measured 2026-12-22: these answer with
    # reasoning switched off; z-ai/glm-5.3:free does not (reasoning is mandatory).
    DEFAULT_FALLBACKS = ("nvidia/nemotron-3.5-lightning:free", "google/gemma-4-31b-it:free",
                         "google/gemma-4-26b-a4b-it:free")
    # The backup answers when time is short: no hidden reasoning by default (with it,
    # the free route returned empty answers on long prompts, 2026-12-22).
    DEFAULT_THINKING = "off"
    THINK_KEY = "reasoning"
    THINK_OFF = {"enabled": False}
    _model_check: Dict[str, Any] = {}

    @staticmethod
    def _breaker() -> resilience.CircuitBreaker:
        return resilience.backup_chat_breaker

    def _extend_payload(self, payload: Dict[str, Any]) -> None:
        chain = [m for m in self.fallback_models if m != self.model_name][:3]
        if chain:
            payload["models"] = chain
            payload["route"] = "fallback"
