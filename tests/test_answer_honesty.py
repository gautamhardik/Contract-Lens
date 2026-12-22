"""Safety and honesty checks: unverified answers, labels, and API exposure."""
import pytest

from src.agent.executor import AgentExecutor
from src.agent.models import AgentRouteCategory, ToolResult, ToolStatus
from src.rag.models import ClaimVerificationStatus, GroundedAnswer, VerificationReport


class _GroundOnlyRegistry:
    """Registry stub: the final grounding call returns a fixed answer."""

    def __init__(self, answer: GroundedAnswer, metadata=None):
        self.answer = answer
        self.metadata = metadata or {}

    def execute_tool(self, call, context):
        return ToolResult(call_id=call.call_id or "c", tool_name=call.tool_name,
                          status=ToolStatus.SUCCESS, output=self.answer, metadata=self.metadata)


def _run(status, mode="llm", text="The supplier must pay within 30 days.", meaning_checked=True):
    answer = GroundedAnswer(query="q", answer_text=text, verification_report=VerificationReport(),
                            grounding_status=status, answer_mode=mode)
    return AgentExecutor(_GroundOnlyRegistry(answer, {"meaning_checked": meaning_checked})).execute_plan(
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


def test_supported_answer_without_meaning_check_is_not_verified():
    resp = _run(ClaimVerificationStatus.SUPPORTED, meaning_checked=False)
    assert "30 days" in resp.answer
    assert resp.metadata["verified"] is False
    assert resp.metadata["meaning_checked"] is False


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


def test_evidence_ids_are_removed_without_leaving_empty_brackets():
    from src.rag.generator import strip_evidence_ids
    assert strip_evidence_ids("None of the passages ([E1] through [E8]) contain it.") == "None of the passages contain it."
    assert strip_evidence_ids("Payment is due in 30 days [E2], [E5].") == "Payment is due in 30 days."
    assert strip_evidence_ids("See ([E3]) and the fee (USD 10) [E4].") == "See and the fee (USD 10)."


def test_structured_facts_are_ranked_by_the_question_before_the_cap():
    """Four extracted facts, at most three reach the model: the one the question is
    about (termination notice, listed last) must be among them."""
    from src.evidence.models import EvidenceBundle, EvidenceSpan
    from src.models.chunk import BoundingBox
    from src.rag.prompts import format_evidence_for_prompt

    def fact(i, text):
        return EvidenceSpan(document_id="d", filename="d.pdf", page_number=i, block_id=f"b{i}", reading_order=0,
                            raw_text=text, normalized_text=text, block_type="fact", is_table=False,
                            bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1))

    spans = [fact(1, "Governing Laws. This Agreement is governed by California law."),
             fact(2, "This Agreement is entered into as of June 1, 2006 (Effective Date)."),
             fact(3, "Payment by HP within forty-five (45) days from the date of invoice."),
             fact(4, "HP may terminate this Agreement upon thirty (30) days prior written notice.")]
    bundle = EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=spans, citations=[], validation_reports=[],
                            is_fully_valid=True, total_spans=4, valid_citations_count=0)
    text, _ = format_evidence_for_prompt(bundle, "How many days' notice is needed to terminate?")
    assert "thirty (30) days prior written notice" in text


def test_passages_enter_the_prompt_in_search_rank_order():
    """With more passages than slots, the cut must fall on the least relevant passage,
    not on the last pages of the contract."""
    from src.evidence.models import EvidenceBundle, EvidenceSpan
    from src.models.chunk import BoundingBox
    from src.rag.prompts import format_evidence_for_prompt
    from tests.test_adaptive_retrieval import make_test_chunk

    chunks = [make_test_chunk(f"c{p}", "d", f"text {p}", page=p) for p in range(1, 13)]
    ranked = list(reversed(chunks))  # search put the last page first
    spans = [EvidenceSpan(document_id="d", filename="d.pdf", page_number=c.provenance.page_start, block_id=f"b{c.chunk_id}",
                          reading_order=0, raw_text=c.text, normalized_text=c.text, block_type="paragraph",
                          is_table=False, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1),
                          metadata={"source_chunk_id": c.chunk_id}) for c in chunks]  # page order
    bundle = EvidenceBundle(query="q", retrieved_chunks=ranked, evidence_spans=spans, citations=[], validation_reports=[],
                            is_fully_valid=True, total_spans=len(spans), valid_citations_count=0)
    text, m = format_evidence_for_prompt(bundle, "q")
    assert "text 12" in text and "text 1\n" not in text and m["E1"].page_number == 12


def test_bare_evidence_ids_in_brackets_are_removed():
    from src.rag.generator import strip_evidence_ids
    assert strip_evidence_ids("The provided passages (E1–E8) address confidentiality.") == "The provided passages address confidentiality."
    assert strip_evidence_ids("Exhibit (E) applies; see (E2, E5).") == "Exhibit (E) applies; see."


def test_answer_with_supported_facts_and_a_caveat_is_not_a_refusal():
    from src.rag.models import ClaimVerificationStatus
    from src.rag.verifier import decide_grounding_status

    class R:
        total_claims, supported_claims, partially_supported_claims = 2, 2, 0
        contradicted_claims, insufficient_evidence_claims = 0, 0

    answer = ("The supplier must give 60 days' written notice under Section 3.2.\n\n"
              "Note: Section 17.1 does not establish a notice period for the supplier.")
    assert decide_grounding_status(answer, R())[0] == ClaimVerificationStatus.SUPPORTED
    refusal = "The available contract evidence does not establish this. Section 17.1 covers other rights."
    assert decide_grounding_status(refusal, R())[0] == ClaimVerificationStatus.INSUFFICIENT_EVIDENCE

    class NoSupport(R):
        supported_claims = 0
    assert decide_grounding_status(answer, NoSupport())[0] == ClaimVerificationStatus.INSUFFICIENT_EVIDENCE


def test_fact_only_answers_are_not_capped_at_three_facts():
    from src.evidence.models import EvidenceBundle, EvidenceSpan
    from src.models.chunk import BoundingBox
    from src.rag.prompts import format_evidence_for_prompt
    spans = [EvidenceSpan(document_id=f"d{i}", filename=f"c{i}.pdf", page_number=1, block_id=f"b{i}", reading_order=0,
                          raw_text=f"Governing law: California (contract {i})", normalized_text=f"Governing law: California (contract {i})",
                          block_type="fact", is_table=False, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1)) for i in range(5)]
    bundle = EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=spans, citations=[], validation_reports=[],
                            is_fully_valid=True, total_spans=5, valid_citations_count=0)
    _, m = format_evidence_for_prompt(bundle, "Which contracts are governed by California law?")
    assert len(m) == 5


def test_no_such_provision_found_is_a_not_found_answer_not_an_unsupported_one():
    from src.rag.verifier import decide_grounding_status
    from src.rag.models import ClaimVerificationStatus, VerificationReport
    report = VerificationReport(total_claims=0, supported_claims=0, partially_supported_claims=0,
                                unsupported_claims=0, contradicted_claims=0, insufficient_evidence_claims=0,
                                results=[])
    status, refused = decide_grounding_status(
        "No non-compete provision appears in the sections of this contract that were searched.", report)
    assert status == ClaimVerificationStatus.INSUFFICIENT_EVIDENCE and refused
