"""Safety and honesty checks: unverified answers, labels, and API exposure."""
import pytest

from src.agent.executor import AgentExecutor
from src.agent.models import AgentRouteCategory, ToolResult, ToolStatus
from src.rag.models import ClaimVerificationStatus, GroundedAnswer, VerificationReport


class _GroundOnlyRegistry:
    """Registry stub: the final grounding call returns a fixed answer."""

    def __init__(self, answer: GroundedAnswer):
        self.answer = answer

    def execute_tool(self, call, context):
        return ToolResult(call_id=call.call_id or "c", tool_name=call.tool_name,
                          status=ToolStatus.SUCCESS, output=self.answer)


def _run(status, mode="llm", text="The supplier must pay within 30 days."):
    answer = GroundedAnswer(query="q", answer_text=text, verification_report=VerificationReport(),
                            grounding_status=status, answer_mode=mode)
    return AgentExecutor(_GroundOnlyRegistry(answer)).execute_plan(
        "q", AgentRouteCategory.DIRECT_RETRIEVAL, [])


@pytest.mark.parametrize("status", [ClaimVerificationStatus.UNSUPPORTED, ClaimVerificationStatus.CONTRADICTED])
def test_unverified_llm_answer_is_withheld(status):
    resp = _run(status)
    assert "30 days" not in resp.answer
    assert resp.metadata["answer_withheld"] is True
    assert resp.metadata["verified"] is False


def test_supported_llm_answer_is_verified_and_shown():
    resp = _run(ClaimVerificationStatus.SUPPORTED)
    assert "30 days" in resp.answer
    assert resp.metadata["verified"] is True
    assert resp.metadata["answer_withheld"] is False


@pytest.mark.parametrize("mode", ["offline", "fallback"])
def test_extractive_answer_is_never_reported_verified(mode):
    resp = _run(ClaimVerificationStatus.SUPPORTED, mode=mode)
    assert resp.metadata["verified"] is False
    assert "30 days" in resp.answer  # verbatim quotes stay visible, labelled unverified


# --- What the API discloses to callers without an admin key ---------------------

@pytest.fixture
def public_client(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api import server
    monkeypatch.setenv("CONTRACTLENS_API_KEYS", "adminkey:admin")
    monkeypatch.setenv("CONTRACTLENS_ANON_ROLE", "viewer")
    old = server.state.load_error
    server.state.load_error = "OSError: /srv/secret/path unreadable"
    yield TestClient(server.app)  # no lifespan: the corpus is not loaded here
    server.state.load_error = old


def test_health_hides_exception_text_from_public(public_client):
    r = public_client.get("/api/health")
    assert r.status_code == 503
    body = r.json()
    assert body["problems"] == ["corpus load failed"]
    assert "secret" not in r.text and "llm" not in body and "auth" not in body


def test_health_shows_details_to_admin(public_client):
    r = public_client.get("/api/health", headers={"X-API-Key": "adminkey"})
    assert "secret" in r.json()["problems"][0]


@pytest.mark.parametrize("path", ["/metrics", "/api/ops/summary"])
def test_operational_endpoints_need_admin(public_client, path):
    assert public_client.get(path).status_code == 403
    assert public_client.get(path, headers={"X-API-Key": "adminkey"}).status_code == 200


def test_api_sends_csp(public_client):
    assert "default-src 'none'" in public_client.get("/healthz").headers["Content-Security-Policy"]


# --- Uploads: nothing left behind --------------------------------------------------

def _pdf(pages=1, tag="alpha"):
    import fitz
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"SERVICES AGREEMENT {tag} page {i + 1}.", fontsize=11)
        page.insert_text((72, 100), "The Supplier shall deliver the services within thirty (30) days.", fontsize=11)
        page.insert_text((72, 128), "This Agreement is governed by the laws of the State of Delaware.", fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def upload_client():
    from fastapi.testclient import TestClient
    from src.api import server
    server.state.is_loaded = False
    server.load_corpus_state(max_docs=1)
    yield TestClient(server.app)
    server.state.is_loaded = False


def _uploaded_pdfs():
    from src.api import corpus_store
    d = corpus_store.uploads_dir()
    return sorted(p.name for p in d.glob("*.pdf")) if d.exists() else []


def test_rejected_file_leaves_no_other_upload_on_disk(upload_client):
    before = _uploaded_pdfs()
    r = upload_client.post("/api/contracts/upload", files=[
        ("files", ("good_one.pdf", _pdf(tag="orphan"), "application/pdf")),
        ("files", ("broken.pdf", b"not a pdf at all", "application/pdf")),
    ])
    assert r.status_code == 400
    assert _uploaded_pdfs() == before  # good_one.pdf must not reappear after a restart


def test_too_many_pages_is_rejected_with_422(upload_client, monkeypatch):
    monkeypatch.setenv("CONTRACTLENS_MAX_UPLOAD_PAGES", "1")
    before = _uploaded_pdfs()
    r = upload_client.post("/api/contracts/upload",
                           files={"file": ("long.pdf", _pdf(pages=3, tag="long"), "application/pdf")})
    assert r.status_code == 422 and "limit" in r.json()["detail"]
    assert _uploaded_pdfs() == before


def test_deleting_an_upload_removes_its_parsed_text(upload_client):
    import hashlib
    from src.api import corpus_store
    data = _pdf(tag="purge")
    r = upload_client.post("/api/contracts/upload", files={"file": ("purge_me.pdf", data, "application/pdf")})
    assert r.status_code == 200, r.text
    digest = hashlib.sha256(data).hexdigest()[:32]
    caches = lambda: list(corpus_store.state_dir().glob(f"{digest}_*.json")) + list(corpus_store.cache_dir().glob(f"{digest}_*.json"))
    assert caches(), "upload should have a parse cache"
    assert upload_client.delete(f"/api/contracts/{r.json()['document_id']}").status_code == 200
    assert caches() == []
    assert "purge_me.pdf" not in _uploaded_pdfs()


def test_forget_removes_only_unshared_vectors(tmp_path):
    import numpy as np
    from src.retrieval.neural_dense import NvidiaEmbeddingRetriever
    r = NvidiaEmbeddingRetriever(api_key="-", model="m", cache_dir=tmp_path)
    cache = {r._key(t): np.ones(2, dtype=np.float32) for t in ("gone", "shared", "other")}
    r._save_cache(cache)
    assert r.forget(["gone", "shared"], keep_texts=["shared"]) == 1
    assert set(r._load_cache()) == {r._key("shared"), r._key("other")}


def test_client_ip_uses_only_platform_set_forwarding_header(monkeypatch):
    from starlette.requests import Request
    from src.api.auth import _client_ip
    scope = {"type": "http", "client": ("10.0.0.1", 1234),
             "headers": [(b"x-vercel-forwarded-for", b"203.0.113.7"), (b"x-forwarded-for", b"6.6.6.6")]}
    monkeypatch.delenv("CONTRACTLENS_CLIENT_IP_HEADER", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    assert _client_ip(Request(scope)) == "10.0.0.1"          # a forgeable header is ignored
    monkeypatch.setenv("VERCEL", "1")
    assert _client_ip(Request(scope)) == "203.0.113.7"       # Vercel sets this one itself
