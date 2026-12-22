"""Limits that protect a public deployment: question quotas, a cap on concurrent
questions, cancellation, the not-loaded state and answer-cache replay."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from src.agent.models import AgentResponse, AgentRouteCategory, AgentTrace
from src.api import auth, server
from src.rag import resilience
from src.rag.models import ClaimVerificationStatus


class FakeAgent:
    def __init__(self, delay=0.0, gate=None):
        self.calls = 0
        self.delay, self.gate = delay, gate

    def process_query(self, query, **_):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(5)
        time.sleep(self.delay)
        return AgentResponse(query=query, answer=f"Answer to {query}", grounding_status=ClaimVerificationStatus.SUPPORTED,
                             trace=AgentTrace(query=query, route=AgentRouteCategory.DIRECT_RETRIEVAL, steps=[], total_latency_ms=1.0, total_tool_calls=0),
                             metadata={"answer_mode": "llm", "verified": True})


@pytest.fixture
def api(monkeypatch):
    agent = FakeAgent()
    monkeypatch.setattr(server.state, "agent", agent)
    monkeypatch.setattr(server.state, "is_loaded", True)
    monkeypatch.setattr(server.state, "query_cache", {})
    monkeypatch.setattr(auth, "_window_counter", auth.WindowCounter())
    monkeypatch.setattr(server, "_query_leases", {})
    monkeypatch.setenv("CONTRACTLENS_ANON_ROLE", "viewer")
    monkeypatch.delenv("CONTRACTLENS_API_KEYS", raising=False)
    monkeypatch.delenv("CONTRACTLENS_API_KEY", raising=False)
    return TestClient(server.app), agent


def test_per_minute_question_quota(api, monkeypatch):
    client, agent = api
    monkeypatch.setenv("CONTRACTLENS_QUERY_RATE_LIMIT", "2")
    assert client.post("/api/query", json={"query": "q1"}).status_code == 200
    assert client.post("/api/query", json={"query": "q2"}).status_code == 200
    r = client.post("/api/query", json={"query": "q3"})
    assert r.status_code == 429 and r.headers.get("Retry-After") == "60"
    assert agent.calls == 2


def test_cached_answers_do_not_use_the_quota(api, monkeypatch):
    client, agent = api
    monkeypatch.setenv("CONTRACTLENS_QUERY_RATE_LIMIT", "1")
    for _ in range(4):
        assert client.post("/api/query", json={"query": "same question"}).status_code == 200
    assert agent.calls == 1


def test_global_daily_budget(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT", "1")
    assert client.post("/api/query", json={"query": "a"}).status_code == 200
    r = client.post("/api/query", json={"query": "b"})
    assert r.status_code == 429 and "daily question budget" in r.json()["detail"]


def test_admin_is_not_limited(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_API_KEYS", "admin-key-123:admin")
    monkeypatch.setenv("CONTRACTLENS_QUERY_RATE_LIMIT", "1")
    for i in range(3):
        r = client.post("/api/query", json={"query": f"q{i}"}, headers={"X-API-Key": "admin-key-123"})
        assert r.status_code == 200


def test_busy_when_all_slots_are_taken(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_MAX_CONCURRENT_QUERIES", "1")
    server._take_query_slot()  # another question holds the only slot
    r = client.post("/api/query", json={"query": "q"})
    assert r.status_code == 503 and r.headers.get("Retry-After") == "5"


def test_slots_are_released_and_leases_expire(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_MAX_CONCURRENT_QUERIES", "1")
    assert client.post("/api/query", json={"query": "one"}).status_code == 200
    assert server._query_leases == {}  # released after the run
    monkeypatch.setenv("CONTRACTLENS_QUERY_BUDGET_SECONDS", "0")
    server._take_query_slot()  # never released (owner went away)
    now = time.monotonic()
    monkeypatch.setattr(server.time, "monotonic", lambda: now + 31)
    assert client.post("/api/query", json={"query": "two"}).status_code == 200


def test_stream_replays_cached_answer_without_running_the_agent(api):
    client, agent = api
    client.post("/api/query", json={"query": "cache me"})
    body = client.post("/api/query/stream", json={"query": "cache me"}).text
    assert agent.calls == 1
    assert "event: complete" in body and '"cached": true' in body


def test_stream_sends_the_checked_answer_once(api):
    client, _ = api
    body = client.post("/api/query/stream", json={"query": "fresh"}).text
    assert body.count("event: token") == 1
    assert body.index("event: status\ndata: {\"step\": \"verified\"") < body.index("event: token")


def test_not_loaded_is_503_not_an_empty_list(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(server.state, "is_loaded", False)
    monkeypatch.setattr(server.state, "loading", True)
    r = client.get("/api/contracts")
    assert r.status_code == 503 and "loading" in r.json()["detail"]
    monkeypatch.setattr(server.state, "loading", False)
    monkeypatch.setattr(server.state, "load_error", "OperationalError: db down")
    r = client.get("/api/contracts")
    assert r.status_code == 503 and "could not be loaded" in r.json()["detail"]
    assert "db down" not in r.text  # no internals to visitors
    assert client.get("/healthz").status_code == 200


def test_not_loaded_still_answers_401_first(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_API_KEYS", "k-123:admin")
    monkeypatch.setenv("CONTRACTLENS_ANON_ROLE", "admin")  # with keys set: every request needs a key
    monkeypatch.setattr(server.state, "is_loaded", False)
    assert client.get("/api/contracts").status_code == 401


def test_cancelled_request_sends_no_more_model_calls():
    event = threading.Event()
    with resilience.cancellable(event):
        assert resilience.call_timeout(10) == 10
        event.set()
        with pytest.raises(resilience.DeadlineExceeded, match="cancelled"):
            resilience.call_timeout(10)
        assert resilience.sleep_within_budget(0.01) is False


def test_session_reports_role(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_API_KEYS", "adm-key-1:admin")
    monkeypatch.setenv("CONTRACTLENS_ANON_ROLE", "viewer")
    assert client.get("/api/session").json()["role"] == "viewer"
    assert client.get("/api/session", headers={"X-API-Key": "adm-key-1"}).json()["role"] == "admin"
    assert client.get("/api/session", headers={"X-API-Key": "wrong"}).json()["role"] is None


def test_busy_does_not_use_quota(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_MAX_CONCURRENT_QUERIES", "1")
    monkeypatch.setenv("CONTRACTLENS_QUERY_RATE_LIMIT", "1")
    lease = server._take_query_slot()
    assert client.post("/api/query", json={"query": "a"}).status_code == 503
    server._release_query_slot(lease)
    assert client.post("/api/query", json={"query": "a"}).status_code == 200  # quota still unused


def test_quota_rejection_releases_the_slot(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("CONTRACTLENS_QUERY_RATE_LIMIT", "0")
    assert client.post("/api/query", json={"query": "a"}).status_code == 429
    assert server._query_leases == {}


def test_slot_released_when_cancelled_before_worker_starts(monkeypatch):
    import asyncio
    monkeypatch.setattr(server, "_query_leases", {})
    monkeypatch.setattr(server.state, "agent", FakeAgent())

    async def scenario():
        lease = server._take_query_slot()
        real = asyncio.to_thread

        async def never_runs(*a, **k):
            await asyncio.sleep(10)

        monkeypatch.setattr(server.asyncio, "to_thread", never_runs)
        task = asyncio.create_task(server._run_query(server.QueryRequest(query="q"), lease=lease))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        monkeypatch.setattr(server.asyncio, "to_thread", real)

    asyncio.run(scenario())
    assert server._query_leases == {}
