"""Answers shown while they are written, facts written once, and complete requests that
are not mistaken for a follow-up."""
import json

import pytest

from src.rag import draft, resilience
from src.rag.generator import (BaseLLMProvider, GroundedAnswerGenerator, LLMUnavailableError,
                               claims_from_answer, parse_answer_payload)
from src.rag.nvidia_provider import NvidiaNIMProvider


@pytest.mark.parametrize("query, standalone", [
    ("summary of both docs", True),
    ("Overview of the two contracts", True),
    ("summarize all contracts", True),
    ("compare these agreements", True),
    ("summary", False),
    ("summarize it", False),
    ("make a table of the same for both contracts", False),
    ("Make that a table", False),
])
def test_a_request_that_names_the_contracts_is_not_a_followup(query, standalone):
    from src.api.server import QueryRequest, _resolve_followup
    req = QueryRequest(query=query, previous_query="What are the termination rights in the Acme agreement?")
    _resolve_followup(req)
    assert (req.query == query) is standalone


def test_claims_are_read_from_sentences_bullets_and_rows():
    claims = claims_from_answer(
        "**30 days' notice** is required (Section 4.2) [E1]. It must be in writing. Email is enough [E2, E3].\n\n"
        "### Exceptions\n"
        "- Breach by Acme Inc. ends it at once. [E4]\n"
        "- A line without a source.\n\n"
        "| Term | Acme | Beta |\n|---|---|---|\n| Notice | 30 days [E1] | 180 days [E5] |\n")
    assert [(c.text, c.evidence_ids) for c in claims] == [
        ("30 days' notice is required (Section 4.2).", ["E1"]),
        ("It must be in writing. Email is enough.", ["E2", "E3"]),
        ("Breach by Acme Inc. ends it at once.", ["E4"]),
        ("Notice; Acme: 30 days", ["E1"]), ("Notice; Beta: 180 days", ["E5"]),
    ]


def test_id_ranges_are_removed_from_the_shown_answer():
    text, claims = parse_answer_payload(json.dumps({"answer": "Net 30 [E1-E3]. Late fees apply [E4, E5]."}))
    assert text == "Net 30. Late fees apply."
    assert [c.evidence_ids for c in claims] == [["E1", "E2", "E3"], ["E4", "E5"]]


class Scripted(BaseLLMProvider):
    is_live, name = True, "scripted"

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, system_prompt, user_prompt, **kwargs):
        self.prompts.append(system_prompt)
        return self.replies.pop(0)


def _bundle():
    from src.evidence.models import EvidenceBundle, EvidenceSpan
    from src.models.canonical import BoundingBox
    span = EvidenceSpan(document_id="d", filename="a.pdf", page_number=1, block_id="b", reading_order=1,
                        bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1),
                        raw_text="Payment is due within 30 days.", normalized_text="Payment is due within 30 days.")
    return EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=[span], citations=[],
                          validation_reports=[], is_fully_valid=True, total_spans=1, valid_citations_count=0)


def test_the_model_is_asked_for_each_fact_once():
    p = Scripted('{"answer": "Payment is due within **30 days** [E1]."}')
    c = GroundedAnswerGenerator(p).generate("When is payment due?", _bundle())
    assert '"claims"' not in p.prompts[0] and c.claims[0].evidence_ids == ["E1"] and "[E1]" not in c.answer_text


def test_an_answer_without_sources_is_asked_again_with_its_claims_listed():
    p = Scripted('{"answer": "Payment is due within 30 days."}',
                 '{"answer": "Payment is due within 30 days.", "claims": [{"text": "Due in 30 days", "evidence_ids": ["E1"]}]}')
    c = GroundedAnswerGenerator(p).generate("When is payment due?", _bundle())
    assert len(p.prompts) == 2 and '"claims"' in p.prompts[1] and len(c.claims) == 1


def test_partial_answer_never_shows_json_or_broken_escapes():
    raw = json.dumps({"answer": 'He said "yes" \\ caf\u00e9\nNext [E1].', "claims": []})
    full = json.loads(raw)["answer"]
    for n in range(len(raw)):
        text, _ = draft.partial_answer(raw[:n])
        assert full.startswith(text)
    assert draft.partial_answer(raw) == (full, True)


def _run(events, listen=True, monkeypatch=None):
    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __iter__(self): return iter(events)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Reply())
    p, seen = NvidiaNIMProvider(api_key="test", max_retries=1), []
    p.breaker = resilience.CircuitBreaker("test")
    with draft.listening(seen.append if listen else None):
        return p, seen, p.generate("s", "u")


def _piece(text, finish=None):
    return ("data: " + json.dumps({"model": "m", "choices": [{"delta": {"content": text}, "finish_reason": finish}]}) + "\n").encode()


def test_streamed_reply_is_shown_as_it_arrives(monkeypatch):
    raw = '{"answer": "Net 30 [E1]. Late fees apply [E2]."}'
    events = [_piece(raw[i:i + 5]) for i in range(0, len(raw), 5)] + [_piece("", "stop"), b"data: [DONE]\n"]
    monkeypatch.setattr(draft.DraftWriter.__init__, "__defaults__", (0.0,))
    _, seen, out = _run(events, monkeypatch=monkeypatch)
    assert out == raw
    text = ""
    for e in seen:
        text = e["text"] if "text" in e else text + e.get("append", "")
        assert "[" not in text and "{" not in text
    assert text == "Net 30. Late fees apply." and seen[-1] == {"done": True} and len(seen) > 3


def test_a_reply_that_stops_halfway_is_a_failure(monkeypatch):
    with pytest.raises(LLMUnavailableError):
        _run([_piece('{"answer": "Net 3')], monkeypatch=monkeypatch)


@pytest.mark.parametrize("query, loaded, selected, expected", [
    ("summary of both docs", ["a", "b"], None, ["a", "b"]),
    ("Compare the liability limits in both contracts", ["a", "b"], None, ["a", "b"]),
    ("Overview of each contract", ["a", "b", "c"], None, ["a", "b", "c"]),
    ("summary of both docs", ["a", "b", "c", "d"], ["b", "d"], ["b", "d"]),
    ("summary of both docs", ["a", "b", "c"], None, []),       # which two?
    ("summary of all contracts", list("abcdefgh"), None, []),  # too many to read each
    ("summary of the contract", ["a", "b"], None, []),
])
def test_a_question_about_both_contracts_reads_each_of_them(query, loaded, selected, expected, monkeypatch):
    from types import SimpleNamespace
    from src.agent import agent
    monkeypatch.setattr("src.catalog.doc_resolver.named_documents", lambda q, c: [])
    catalog = SimpleNamespace(documents={d: None for d in loaded})
    ids = agent.contracts_meant_together(query, selected, catalog)
    assert ids == expected
    if ids:
        calls = agent.plan_comparison(query, ids, catalog)
        assert [c.arguments["filter_doc_ids"] for c in calls if c.tool_name == "search_contract_evidence"] == [[d] for d in ids]


def test_a_stalled_service_is_left_sooner_for_streams_and_checks():
    from src.rag.generator import FailoverLLMProvider
    seen = []

    class Primary(BaseLLMProvider):
        timeout_seconds, name = 40, "p"

        def generate(self, s, u, purpose="answer", max_seconds=None):
            seen.append(max_seconds)
            return "{}"

    f = FailoverLLMProvider(Primary(), Primary())
    f.generate("s", "u")
    f.generate("s", "u", purpose="judge")
    with draft.listening(lambda e: None):
        f.generate("s", "ANSWER FORMAT table")
    assert seen == [22, 14, 12]


@pytest.mark.parametrize("thing", ["this contract", "this agreement", "these contracts"])
def test_not_found_is_recognised_in_any_wording(thing):
    from src.rag.models import ClaimVerificationStatus
    from src.rag.verifier import ClaimVerifier, decide_grounding_status
    status, missing = decide_grounding_status(f"No exclusivity provision appears in the sections of {thing} that were searched.",
                                              ClaimVerifier.verify_all_claims(claims=[], evidence_map={}))
    assert missing and status == ClaimVerificationStatus.INSUFFICIENT_EVIDENCE
