"""Resilience of calls to the hosted model API (src/rag/resilience.py)."""
import io
import time
import urllib.error
from email.message import Message

import numpy as np
import pytest

from src.rag import resilience
from src.rag.generator import LLMUnavailableError
from src.rag.nvidia_provider import NvidiaNIMProvider


def _http_error(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://x", code, "err", headers, io.BytesIO(b"busy"))


def _ok(content='{"answer": "fine"}'):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "usage": {}}


@pytest.fixture(autouse=True)
def _fresh_breakers(monkeypatch):
    resilience.chat_breaker.reset()
    resilience.embedding_breaker.reset()
    sleeps = []
    monkeypatch.setattr(resilience.time, "sleep", lambda s: sleeps.append(s))
    yield sleeps
    resilience.chat_breaker.reset()
    resilience.embedding_breaker.reset()


def _provider(monkeypatch, responses, attempts=3):
    p = NvidiaNIMProvider(api_key="test", max_retries=attempts)
    calls = []

    def fake_post(payload, timeout=None):
        calls.append(timeout)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(p, "_post", fake_post)
    return p, calls


def test_retry_after_is_honoured(monkeypatch, _fresh_breakers):
    p, calls = _provider(monkeypatch, [_http_error(429, "3"), _ok()])
    assert p.generate("s", "u") == '{"answer": "fine"}'
    assert _fresh_breakers == [3.0]
    assert len(calls) == 2


def test_retry_after_http_date_and_cap(monkeypatch):
    assert resilience.parse_retry_after("bogus") is None
    future = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() + 600))
    assert 500 < resilience.parse_retry_after(future) <= 600
    monkeypatch.setenv("CONTRACTLENS_LLM_MAX_RETRY_AFTER", "5")
    assert resilience.backoff_delay(1, retry_after=600) == 5


def test_jittered_backoff_is_bounded():
    delays = [resilience.backoff_delay(3) for _ in range(200)]
    assert all(0 <= d <= 4.0 for d in delays)
    assert len({round(d, 3) for d in delays}) > 50  # random, not a fixed step


def test_no_sleep_after_last_attempt(monkeypatch, _fresh_breakers):
    p, calls = _provider(monkeypatch, [_http_error(503), _http_error(503)], attempts=2)
    with pytest.raises(LLMUnavailableError):
        p.generate("s", "u")
    assert len(calls) == 2
    assert len(_fresh_breakers) == 1  # one wait between the two tries, none after


def test_client_errors_are_not_retried(monkeypatch):
    p, calls = _provider(monkeypatch, [_http_error(401), _ok()])
    with pytest.raises(LLMUnavailableError):
        p.generate("s", "u")
    assert len(calls) == 1
    assert resilience.chat_breaker.state == "closed"  # a bad key is not an outage


def test_circuit_opens_then_fails_fast_then_recovers(monkeypatch):
    breaker = resilience.CircuitBreaker("t", failure_threshold=3, cooldown_seconds=30)
    now = [1000.0]
    monkeypatch.setattr(resilience.time, "monotonic", lambda: now[0])
    for _ in range(3):
        breaker.before_call()
        breaker.record_failure()
    assert breaker.state == "open"
    with pytest.raises(resilience.CircuitOpenError):
        breaker.before_call()
    now[0] += 31
    breaker.before_call()  # one trial allowed
    with pytest.raises(resilience.CircuitOpenError):
        breaker.before_call()  # but only one at a time
    breaker.record_success()
    assert breaker.state == "closed"


def test_open_circuit_skips_the_network(monkeypatch):
    p, calls = _provider(monkeypatch, [_ok()])
    for _ in range(resilience.chat_breaker.failure_threshold):
        resilience.chat_breaker.record_failure()
    with pytest.raises(LLMUnavailableError, match="paused"):
        p.generate("s", "u")
    assert calls == []


def test_deadline_shortens_timeout_and_stops_retries(monkeypatch, _fresh_breakers):
    p, calls = _provider(monkeypatch, [_http_error(503, "30"), _ok()])
    with resilience.deadline(10):
        with pytest.raises(LLMUnavailableError, match="no time left"):
            p.generate("s", "u")
    assert len(calls) == 1 and calls[0] <= 10
    assert _fresh_breakers == []  # did not sleep 20 s into a 10 s budget


def test_used_up_deadline_raises_before_calling(monkeypatch):
    p, calls = _provider(monkeypatch, [_ok()])
    with resilience.deadline(0):
        with pytest.raises(LLMUnavailableError, match="budget"):
            p.generate("s", "u")
    assert calls == []


def test_deadline_travels_into_threads():
    import asyncio

    async def run():
        with resilience.deadline(50):
            return await asyncio.to_thread(resilience.remaining)

    left = asyncio.run(run())
    assert left is not None and 0 < left <= 50


def test_thinking_off_per_call(monkeypatch):
    p, _ = _provider(monkeypatch, [_ok(), _ok()])
    sent = []
    orig = p._post
    monkeypatch.setattr(p, "_post", lambda payload, timeout=None: (sent.append(dict(payload)), orig(payload, timeout))[1])
    p.thinking = True
    p.generate("s", "u", thinking=False)
    p.generate("s", "u")
    assert sent[0].get("chat_template_kwargs") == {"enable_thinking": False}
    assert "chat_template_kwargs" not in sent[1]


def test_transient_embedding_failure_is_not_cached_as_zeros(monkeypatch, tmp_path):
    from src.retrieval.neural_dense import EmbeddingUnavailableError, NvidiaEmbeddingRetriever

    r = NvidiaEmbeddingRetriever(api_key="k", cache_dir=str(tmp_path))
    calls = {"n": 0}

    def fake_embed(texts, input_type):
        calls["n"] += 1
        if calls["n"] == 1:
            raise EmbeddingUnavailableError("HTTP 422: refused", transient=False)
        raise EmbeddingUnavailableError("HTTP 503: down", transient=True)

    monkeypatch.setattr(r, "_embed", fake_embed)
    text_chunk = type("C", (), {"text": "Payment is due within thirty days."})()
    with pytest.raises(EmbeddingUnavailableError):
        r._embed_one_tolerant(text_chunk)


def test_refused_embedding_still_gets_zero_vector(monkeypatch, tmp_path):
    from src.retrieval.neural_dense import EmbeddingUnavailableError, NvidiaEmbeddingRetriever

    r = NvidiaEmbeddingRetriever(api_key="k", cache_dir=str(tmp_path))
    monkeypatch.setattr(r, "_embed", lambda texts, t: (_ for _ in ()).throw(EmbeddingUnavailableError("HTTP 422", transient=False)))
    vec = r._embed_one_tolerant(type("C", (), {"text": "x"})())
    assert not np.any(vec)


def test_provider_outage_reported_as_400_is_transient(monkeypatch, tmp_path):
    """NVIDIA reports a down model as HTTP 400 "DEGRADED function cannot be invoked".
    That must not be cached as a refused passage (a zero vector)."""
    from src.retrieval import neural_dense
    from src.retrieval.neural_dense import EmbeddingUnavailableError, NvidiaEmbeddingRetriever

    r = NvidiaEmbeddingRetriever(api_key="k", cache_dir=str(tmp_path))
    body = b'{"status":400,"detail":"Function id \'x\': DEGRADED function cannot be invoked"}'

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError("u", 400, "Bad Request", Message(), io.BytesIO(body))

    monkeypatch.setattr(neural_dense.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(EmbeddingUnavailableError) as exc:
        r._embed(["text"], "passage")
    assert exc.value.transient


def test_mass_refusal_is_treated_as_outage_and_not_cached(monkeypatch, tmp_path):
    from src.retrieval.neural_dense import EmbeddingUnavailableError, NvidiaEmbeddingRetriever

    r = NvidiaEmbeddingRetriever(api_key="k", cache_dir=str(tmp_path), batch_size=8)
    monkeypatch.setattr(r, "_embed", lambda texts, t: (_ for _ in ()).throw(EmbeddingUnavailableError("HTTP 400: bad", transient=False)))
    chunks = [type("C", (), {"text": f"clause number {i}", "chunk_id": str(i), "document_id": "d"})() for i in range(8)]
    with pytest.raises(EmbeddingUnavailableError):
        r.index(chunks)
    assert not any(tmp_path.glob("*.npz")) or not np.load(next(tmp_path.glob("*.npz")))["keys"].size
