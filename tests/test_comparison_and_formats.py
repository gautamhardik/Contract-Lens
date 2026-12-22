"""Comparisons use the contracts named; long formats survive one badly worded line."""
import json
from types import SimpleNamespace

import pytest

from src.agent.agent import plan_comparison
from src.catalog.catalog import ContractCatalog
from src.catalog.doc_resolver import named_documents
from src.models.canonical import BoundingBox
from src.evidence.models import EvidenceSpan
from src.rag.formats import missing_structure, repair_csv, topic_terms
from src.rag.models import ClaimVerificationStatus as St, GroundedClaim
from src.rag.verifier import ClaimVerifier, apply_judge, summarize_results


@pytest.fixture
def catalog(monkeypatch):
    names = {"doc_1": "Northwind Supply Agreement.pdf", "doc_2": "Contoso Services MSA.pdf", "doc_3": "Fabrikam License.pdf"}

    def resolve(text, _catalog, margin=0.5):
        return next((d for d, n in names.items() if n.split()[0].lower() in text.lower()), None)
    monkeypatch.setattr("src.catalog.doc_resolver.resolve_document", resolve)
    return SimpleNamespace(documents=names, parent_child_candidates={})


def test_comparison_reads_only_the_contracts_named(catalog):
    q = "Compare the governing law and payment terms of the Northwind and Contoso agreements side by side"
    assert named_documents(q, catalog) == ["doc_1", "doc_2"]
    calls = plan_comparison(q, None, catalog)
    assert [c.tool_name for c in calls] == ["get_contract_details", "search_contract_evidence"] * 2
    assert [c.arguments["filter_doc_ids"] for c in calls[1::2]] == [["doc_1"], ["doc_2"]]


def test_comparison_of_everything_uses_the_table_and_selection_wins(catalog):
    assert [c.tool_name for c in plan_comparison("Compare all contracts by governing law", None, catalog)] == ["compare_documents"]
    calls = plan_comparison("Compare these", ["doc_2", "doc_3"], catalog)
    assert {tuple(c.arguments.get("filter_doc_ids", [])) for c in calls} == {(), ("doc_2",), ("doc_3",)}


def _span(text):
    return {"E1": EvidenceSpan(document_id="d", filename="d.pdf", page_number=1, block_id="b", reading_order=0, raw_text=text,
                               normalized_text=text, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1), block_type="paragraph", is_table=False)}


def _check(claim, text):
    return ClaimVerifier.verify_claim(GroundedClaim(claim_id="c", text=claim, evidence_ids=["E1"]), _span(text))


def test_needing_approval_agrees_with_not_without_approval():
    r = _check("Acme must obtain written approval before using any promotional materials to promote the services.",
               "Acme shall not use any promotional materials to promote the services without written approval.")
    assert r.status != St.CONTRADICTED, r.reason


def test_claim_with_two_duties_is_not_a_contradiction():
    r = _check("The coverage must be primary as to other insurance and must not exclude contractual liability.",
               "The coverage shall be primary as to other insurance. The coverage shall not exclude contractual liability.")
    assert r.status != St.CONTRADICTED, r.reason


def test_plain_opposites_are_still_contradictions():
    assert _check("Acme may assign this Agreement to any affiliate.",
                  "Acme may not assign this Agreement to any affiliate.").status == St.CONTRADICTED


@pytest.mark.parametrize("claim, text, expected", [
    ("Acme may assign this Agreement to any affiliate.", "Acme may not assign this Agreement to any affiliate.", St.PARTIALLY_SUPPORTED),
    ("Payment is due within 45 days.", "Payment is due within 30 days.", St.UNSUPPORTED),
])
def test_meaning_check_softens_wording_only_never_numbers_and_never_to_supported(claim, text, expected):
    c, spans = GroundedClaim(claim_id="c", text=claim, evidence_ids=["E1"]), _span(text)
    report = summarize_results([c], [ClaimVerifier.verify_claim(c, spans)], spans)
    after = apply_judge([c], report, {"c": "supported"}, {}, spans)
    assert after.results[0].status == expected and not after.results[0].is_supported


def test_missing_table_is_noticed_and_csv_is_repaired():
    assert missing_structure("Make a risk register for the Acme MSA", "The following risks were found.")
    assert missing_structure("Make a risk register for the Acme MSA", "| Risk | Why |\n|---|---|\n| a | b |") is None
    fixed = repair_csv("```csv\nsection,terms\n9.1,Due in 45 days, unless disputed\n```")
    assert '9.1,"Due in 45 days, unless disputed"' in fixed
    good = "```csv\na,b\n1,2\n```"
    assert repair_csv(good) == good


def test_draft_without_its_table_is_asked_for_again():
    from src.rag.generator import GroundedAnswerGenerator
    from src.evidence.models import EvidenceBundle
    prompts = []

    class M:
        is_live, name = True, "m"

        def generate(self, system_prompt, user_prompt, **kw):
            prompts.append(user_prompt)
            a = "The table follows." if len(prompts) == 1 else "| Risk | Why |\n|---|---|\n| Late fees | 9.1 |"
            return json.dumps({"answer": a, "claims": [{"text": "Late fees apply.", "evidence_ids": ["E1"]}]})
    spans = list(_span("Late fees apply.").values())
    b = EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=spans, citations=[], validation_reports=[],
                       is_fully_valid=True, total_spans=1, valid_citations_count=0)
    out = GroundedAnswerGenerator(M()).generate("Risk register for the Acme MSA", b)
    assert "| Late fees |" in out.answer_text and len(prompts) == 2


def test_whole_contract_requests_search_for_topics():
    assert "definitions" in topic_terms("Glossary of defined terms in the Acme MSA", "Acme MSA")
    assert "termination" in topic_terms("Write a report on the Acme MSA", "Acme MSA")
    assert topic_terms("Which law governs the Acme MSA?", "Which law governs the Acme MSA?") == ""


def test_dropped_connection_is_retried_once(monkeypatch):
    from src.rag.generator import FailoverLLMProvider, LLMUnavailableError
    monkeypatch.setenv("CONTRACTLENS_RECONNECT_SECONDS", "0.01")

    class Flaky:
        is_live, name, calls = True, "p", 0

        def generate(self, *a, **k):
            self.calls += 1
            if self.calls == 1:
                raise LLMUnavailableError("URLError: getaddrinfo failed")
            return "ok"
    assert FailoverLLMProvider(Flaky(), Flaky()).generate("s", "u") == "ok"


def test_steps_on_one_line_become_a_list():
    from src.rag.formats import unroll_steps
    out = unroll_steps("1. Give notice (Section 9.1(1)). 2. Wait 30 days. 3. Terminate.")
    assert out.split("\n") == ["1. Give notice (Section 9.1(1)).", "2. Wait 30 days.", "3. Terminate."]
    keep = "See Section 3. The fee is 2. Nothing else."
    assert unroll_steps(keep) == keep


def test_table_is_built_from_claims_when_the_model_leaves_it_out_twice():
    from src.rag.generator import GroundedAnswerGenerator
    from src.evidence.models import EvidenceBundle

    class M:
        is_live, name = True, "m"

        def generate(self, *a, **k):
            return json.dumps({"answer": "The register follows.", "claims": [{"text": "Late fees apply.", "evidence_ids": ["E1"]}]})
    b = EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=list(_span("Late fees apply.").values()), citations=[],
                       validation_reports=[], is_fully_valid=True, total_spans=1, valid_citations_count=0)
    out = GroundedAnswerGenerator(M()).generate("Obligations register for the Acme MSA", b).answer_text
    assert "| Late fees apply. | p. 1 |" in out


@pytest.mark.parametrize("claim, text, ok", [
    ("The fee is $1,000.00.", "The fee is $1000.", True), ("The fee is $1,000.00.", "The fee is $1,500.00.", False),
    ("Acme must keep records and Beta may examine them.", "Acme shall keep records and permit Beta to examine them.", True),
])
def test_amounts_and_mixed_duties(claim, text, ok):
    assert _check(claim, text).is_supported == ok, _check(claim, text).reason


def test_gap_notes_are_not_counted_when_there_are_facts():
    from src.rag.verifier import without_gap_notes
    fact = GroundedClaim(claim_id="a", text="Payment is due in 45 days.", evidence_ids=["E1"])
    gap = GroundedClaim(claim_id="b", text="The Beta agreement does not state a currency.", evidence_ids=[])
    assert without_gap_notes([fact, gap]) == [fact] and without_gap_notes([gap]) == [gap]


def test_reserved_right_supports_may_and_inline_bullets_are_split():
    from src.rag.formats import unroll_steps
    r = _check("HP may terminate this Agreement at any time upon thirty (30) days notice.",
               "HP reserves the right to terminate this Agreement at any time upon thirty (30) days notice, and Supplier shall comply.")
    assert r.is_supported, r.reason
    out = unroll_steps("A services contract. - Fees are due monthly. - Either side may leave.")
    assert out.split("\n") == ["A services contract.", "", "- Fees are due monthly.", "- Either side may leave."]


def test_table_over_all_contracts_shows_the_asked_fields_with_sources():
    from src.agent.tools import CompareDocumentsArgs, CompareDocumentsTool
    from src.ingestion.extractor import ContractIntelligenceExtractor
    from tests.test_extraction_generalisation import _doc
    x, intel = ContractIntelligenceExtractor(), {}
    for did, text in (("d1", "Payment is due within forty-five (45) days after receipt of invoice. This Agreement is governed by the laws of the State of Texas."),
                      ("d2", "This Agreement is governed by the laws of the State of Nevada.")):
        intel[did] = x.extract(_doc(text)).model_copy(update={"document_id": did, "filename": f"{did}.pdf"})
    tool = CompareDocumentsTool(intel, [])
    r = tool.execute(CompareDocumentsArgs(question="Compare payment terms across the agreements"), None)
    assert "| Contract | Payment terms |" in r.output["answer"] and "Governing law" not in r.output["answer"]
    assert "| d1 | 45 days |" in r.output["answer"] and "| d2 | Not stated |" in r.output["answer"]
    assert len(r.citations) == 1 and r.citations[0].snippet
