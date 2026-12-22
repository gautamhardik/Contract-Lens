"""Resilience for calls to the hosted model API (chat and embeddings).

The free NVIDIA API is rate limited and is sometimes overloaded. Without care, a slow or
failing endpoint holds every request until the hosting platform kills it. This module
gives every outbound model call the same four protections:

- **Deadline.** A request sets a total time budget (`deadline(seconds)`); every call made
  while it runs shortens its own timeout to what is left and does not start a retry it
  cannot finish. The budget travels with the request through threads (contextvars).
- **Retry-After.** A 429 or 503 that says how long to wait is honoured (capped).
- **Jittered back-off.** Otherwise retries wait a random time up to an exponential cap,
  so parallel requests do not retry in lock step.
- **Circuit breaker.** After several consecutive failures the endpoint is treated as
  down for a cool-down period: calls fail at once instead of each waiting for a timeout.
  One trial call is let through after the cool-down; success closes the circuit.

Environment (all optional):
- CONTRACTLENS_LLM_BREAKER_FAILURES   consecutive failures that open the circuit (5)
- CONTRACTLENS_LLM_BREAKER_COOLDOWN   seconds the circuit stays open (30)
- CONTRACTLENS_LLM_MAX_RETRY_AFTER    longest Retry-After honoured, in seconds (20)
"""

from __future__ import annotations

import contextlib
import contextvars
import email.utils
import random
import threading
import time
from typing import Iterator, Optional

from src.env import env_float, env_int

_deadline: contextvars.ContextVar[Optional[float]] = contextvars.ContextVar("contractlens_deadline", default=None)
_cancel: contextvars.ContextVar[Optional[threading.Event]] = contextvars.ContextVar("contractlens_cancel", default=None)


class DeadlineExceeded(RuntimeError):
    """The request's time budget is used up."""


class CircuitOpenError(RuntimeError):
    """The endpoint failed repeatedly and is being given time to recover."""


@contextlib.contextmanager
def deadline(seconds: float) -> Iterator[None]:
    """Give the code inside a total time budget. Nested budgets keep the earlier end."""
    end = time.monotonic() + max(0.0, seconds)
    current = _deadline.get()
    token = _deadline.set(end if current is None else min(current, end))
    try:
        yield
    finally:
        _deadline.reset(token)


@contextlib.contextmanager
def cancellable(event: Optional[threading.Event]) -> Iterator[None]:
    """Model calls made inside stop being sent once `event` is set (the visitor
    pressed Stop or closed the page): the work left ends quickly instead of running
    to the end of its budget."""
    token = _cancel.set(event)
    try:
        yield
    finally:
        _cancel.reset(token)


def cancelled() -> bool:
    event = _cancel.get()
    return bool(event is not None and event.is_set())


def remaining() -> Optional[float]:
    """Seconds left in the current budget, or None when no budget is set."""
    end = _deadline.get()
    return None if end is None else end - time.monotonic()


def call_timeout(default: float, minimum: float = 1.0) -> float:
    """Timeout for one call: the default, shortened to the budget left.

    Raises DeadlineExceeded when less than `minimum` seconds are left, because a call
    that cannot finish only wastes the time the caller has to fall back.
    """
    if cancelled():
        raise DeadlineExceeded("request cancelled by the client")
    left = remaining()
    if left is None:
        return default
    if left < minimum:
        raise DeadlineExceeded(f"time budget used up ({left:.1f}s left)")
    return min(default, left)


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Seconds to wait from a Retry-After header (seconds or HTTP date)."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - time.time())


def backoff_delay(attempt: int, retry_after: Optional[float] = None,
                  base: float = 0.5, cap: float = 8.0) -> float:
    """Wait before retry number `attempt` (1-based).

    A Retry-After value wins (capped by CONTRACTLENS_LLM_MAX_RETRY_AFTER); otherwise
    "full jitter": a random time between 0 and min(cap, base * 2**attempt).
    """
    if retry_after is not None:
        return min(retry_after, env_float("CONTRACTLENS_LLM_MAX_RETRY_AFTER", 20.0))
    return random.uniform(0.0, min(cap, base * (2 ** attempt)))


def sleep_within_budget(seconds: float) -> bool:
    """Sleep unless that would leave no time for the next try. Returns False to stop."""
    if cancelled():
        return False
    left = remaining()
    if left is not None and seconds + 1.0 >= left:
        return False
    time.sleep(seconds)
    return True


class CircuitBreaker:
    """Consecutive-failure circuit breaker, shared by all requests in one process.

    Every call that `before_call` lets through must end in record_success (the service
    answered, even with "bad request"), record_failure, or release_trial."""

    TRIAL_SECONDS = 180.0

    def __init__(self, name: str, failure_threshold: Optional[int] = None,
                 cooldown_seconds: Optional[float] = None):
        self.name = name
        self.failure_threshold = failure_threshold or env_int("CONTRACTLENS_LLM_BREAKER_FAILURES", 5)
        self.cooldown_seconds = cooldown_seconds or env_float("CONTRACTLENS_LLM_BREAKER_COOLDOWN", 30.0)
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: Optional[float] = None
        self._trial_in_flight = False
        self._trial_started = 0.0

    @property
    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> str:
        if self._opened_at is None:
            return "closed"
        if time.monotonic() - self._opened_at >= self.cooldown_seconds:
            return "half_open"
        return "open"

    def before_call(self) -> None:
        """Raise CircuitOpenError if calls should not go out now."""
        with self._lock:
            state = self._state_locked()
            if state == "closed":
                return
            # One trial at a time. A trial that never reported back (its thread died) does
            # not count for ever: after TRIAL_SECONDS another one may go.
            stale = time.monotonic() - self._trial_started > self.TRIAL_SECONDS
            if state == "half_open" and (not self._trial_in_flight or stale):
                self._trial_in_flight = True
                self._trial_started = time.monotonic()
                return
            left = self.cooldown_seconds - (time.monotonic() - (self._opened_at or 0.0))
        raise CircuitOpenError(f"{self.name} is failing; calls paused for {max(0.0, left):.0f}s")

    def release_trial(self) -> None:
        """The call let through was not made after all (cancelled, no time left)."""
        with self._lock:
            self._trial_in_flight = False

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None
            self._trial_in_flight = False

    def record_failure(self) -> None:
        with self._lock:
            self._trial_in_flight = False
            self._failures += 1
            if self._opened_at is not None or self._failures >= self.failure_threshold:
                opened = self._opened_at is None or self._state_locked() != "open"
                self._opened_at = time.monotonic()
                if opened:
                    _record_open(self.name)

    def reset(self) -> None:
        self.record_success()

    def snapshot(self) -> dict:
        with self._lock:
            return {"state": self._state_locked(), "consecutive_failures": self._failures}


def _record_open(name: str) -> None:
    try:
        from src.api.observability import metrics
        metrics.inc("contractlens_circuit_opened_total", endpoint=name)
    except Exception:
        pass


# One breaker per remote service: chat failures should not stop embeddings and vice versa.
chat_breaker = CircuitBreaker("nvidia-chat")
embedding_breaker = CircuitBreaker("nvidia-embeddings")
backup_chat_breaker = CircuitBreaker("openrouter-chat")

# HTTP statuses worth retrying: timeouts, rate limits and server-side failures.
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
