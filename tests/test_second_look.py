"""Before saying a contract does not answer, it is searched once more with other wording."""
import inspect
import json

import pytest

from src.agent.executor import AgentExecutor
from src.agent.models import AgentRouteCategory, ToolCall
from src.agent.tools import BuildGroundedAnswerTool, SearchContractEvidenceTool, ToolRegistry
from src.evidence.resolver import EvidenceResolver
from src.retrieval.clause_terms import second_search_query


def test_terms_cover_common_questions_and_nothing_else():
    assert "in no event" in second_search_query("Is liability capped?")
    assert "books and records" in second_search_query("Can either side audit the other?")
    assert second_search_query("What is the weather?") == ""


def test_judge_passes_the_no_reasoning_switch_through_the_failover_wrapper():
    from src.models.canonical import BoundingBox
    from src.evidence.models import EvidenceSpan
    from src.rag.generator import FailoverLLMProvider
    from src.rag.judge import judge_answer
    from src.rag.models import GroundedClaim
    seen = {}

    class P:
        is_live, name = True, "p"

        def generate(self, system_prompt, user_prompt, purpose="answer", thinking=None):
            seen["thinking"] = thinking
            return json.dumps({"verdicts": [{"id": "S1", "verdict": "supported"}], "answers_question": True})

    span = EvidenceSpan(document_id="d", filename="d.pdf", page_number=1, block_id="b", reading_order=0,
                        raw_text="x", normalized_text="x", bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1),
                        block_type="paragraph", is_table=False)
    judge_answer(FailoverLLMProvider(P(), P()), "q", "a",
                 [GroundedClaim(claim_id="c", text="x", evidence_ids=["E1"])], {"E1": span})
    assert seen["thinking"] is False


@pytest.fixture
def rig():
    """One 12-chunk contract; the first search is starved so the clause is only found on the second."""
    from src.models.canonical import BlockType, BoundingBox, CanonicalBlock, CanonicalDocument, CanonicalPage
    from src.retrieval.chunking import SectionAwareChunker  # noqa: F401  (import check)
    from src.rag.generator import GroundedAnswerGenerator
    from tests.test_adaptive_retrieval import make_test_chunk
    texts = {"cap": "In no event shall aggregate liability exceed the amount paid.", "x1": "Is anything here about notices.",
             "x2": "Deliveries are weekly."}
    box = BoundingBox(x0=0, y0=0, x1=1, y1=1)
    blocks = [CanonicalBlock(block_id=f"blk_{k}", document_id="d", block_type=BlockType.PARAGRAPH, raw_text=t, normalized_text=t,
                             page_number=1, reading_order=i, bbox=box) for i, (k, t) in enumerate(texts.items())]
    doc = CanonicalDocument(document_id="d", filename="d.pdf", file_size=1, page_count=1,
                            pages=[CanonicalPage(page_number=1, width=612, height=792, blocks=blocks)])
    chunks = {k: make_test_chunk(k, "d", t) for k, t in texts.items()}

    class Retriever:
        def retrieve(self, query, top_k=10, filter_doc_ids=None):
            keys = ["cap", "x1"] if "in no event" in query else ["x1", "x2"]
            return [(chunks[k], 1.0) for k in keys]

    class Model:
        is_live, name = True, "m"

        def __init__(self):
            self.answers = 0

        def generate(self, system_prompt, user_prompt, purpose="answer", **kw):
            if purpose == "judge":
                return json.dumps({"verdicts": [{"id": "S1", "verdict": "supported"}], "answers_question": True,
                                   "unsupported_content": False})
            self.answers += 1
            if "aggregate liability" not in user_prompt:
                return json.dumps({"answer": "The available contract evidence does not establish this.", "claims": []})
            text = "Aggregate liability shall not exceed the amount paid."
            return json.dumps({"answer": f"**Yes.** {text} [E1]", "claims": [
                {"text": "In no event shall aggregate liability exceed the amount paid.", "evidence_ids": ["E1"]}]})

    model, reg = Model(), ToolRegistry()
    reg.register(SearchContractEvidenceTool(Retriever(), EvidenceResolver([doc])))
    reg.register(BuildGroundedAnswerTool(GroundedAnswerGenerator(provider=model)))

    def ask(question="Is liability capped?", scope=("d",)):
        call = ToolCall(tool_name="search_contract_evidence", call_id="c",
                        arguments={"query": question, "top_k": 2, "filter_doc_ids": list(scope) if scope else None})
        return AgentExecutor(reg).execute_plan(question, AgentRouteCategory.DIRECT_RETRIEVAL, [call])
    return ask, model


def test_second_look_finds_the_clause_the_first_search_missed(rig):
    ask, model = rig
    r = ask()
    assert "amount paid" in r.answer and not r.is_insufficient_evidence and model.answers == 2


def test_no_second_look_without_one_selected_contract_or_when_switched_off(rig, monkeypatch):
    ask, model = rig
    assert ask(scope=None).is_insufficient_evidence and model.answers == 1
    monkeypatch.setenv("CONTRACTLENS_SECOND_LOOK", "off")
    assert ask().is_insufficient_evidence and model.answers == 2
