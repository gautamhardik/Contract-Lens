"""Rejected answers are corrected and checked again; contracts with several dates name them all."""
import json
from types import SimpleNamespace as N

import pytest

from src.agent.tools import BuildGroundedAnswerArgs, BuildGroundedAnswerTool
from src.evidence.models import EvidenceBundle, EvidenceSpan
from src.models.canonical import BoundingBox
from src.rag.generator import BaseLLMProvider, GroundedAnswerGenerator
from src.rag.models import ClaimVerificationStatus as Status
from src.rag.models import GroundedClaim
from src.rag.verifier import ClaimVerifier
from src.temporal.agreement_dates import asks_for_agreement_date, differing_dates
from src.temporal.dates import find_dates

BOX = BoundingBox(x0=0, y0=0, x1=1, y1=1)


def _block(text, page=1, bid="b1"):
    return N(raw_text=text, normalized_text=text, page_number=page, block_id=bid, reading_order=0, bbox=BOX,
             section_number=None, section_title=None)


def _bundle(text):
    sp = EvidenceSpan(document_id="d", filename="a.pdf", page_number=1, block_id="b1", reading_order=0, bbox=BOX,
                      raw_text=text, normalized_text=text)
    return EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=[sp], citations=[], validation_reports=[],
                          is_fully_valid=True, total_spans=1, valid_citations_count=0)


class Scripted(BaseLLMProvider):
    """Answers in turn; the judge rejects statements containing `bad`."""
    is_live, name = True, "scripted"

    def __init__(self, *answers, bad="No party"):
        self.answers, self.bad, self.prompts = list(answers), bad, []

    def generate(self, system_prompt, user_prompt, purpose="answer", **kwargs):
        if purpose == "judge":
            lines = [x for x in user_prompt.split("STATEMENTS:")[1].splitlines() if x.startswith("S")]
            verdicts = [{"id": x.split()[0], "verdict": "not_supported" if self.bad in x else "supported",
                         "reason": "Passage only restricts Party B." if self.bad in x else ""} for x in lines]
            return json.dumps({"verdicts": verdicts, "answers_question": True, "unsupported_content": False})
        self.prompts.append(user_prompt)
        return json.dumps({"answer": self.answers.pop(0)})


CLAUSE = "Party B may not assign its rights and obligations hereunder without Party A's consent in writing."
WRONG = "No party may assign its rights without written consent [E1]."
RIGHT = "Party B may not assign its rights and obligations without Party A's consent in writing [E1]."


def _ask(provider, query="Can a party assign this agreement?", text=CLAUSE, documents=None):
    tool = BuildGroundedAnswerTool(GroundedAnswerGenerator(provider))
    return tool.execute(BuildGroundedAnswerArgs(query=query, evidence_bundle=_bundle(text)), N(documents=documents or {}))


def test_a_rejected_answer_is_corrected_and_checked_again():
    p = Scripted(WRONG, RIGHT)
    res = _ask(p)
    assert res.output.grounding_status == Status.SUPPORTED and res.output.answer_text.startswith("Party B")
    assert res.metadata["corrected_after_check"] and "only restricts Party B" in p.prompts[1]


def test_a_correction_that_fails_too_changes_nothing():
    p = Scripted(WRONG, WRONG)
    res = _ask(p)
    assert res.output.grounding_status == Status.UNSUPPORTED and not res.metadata["corrected_after_check"]
    assert len(p.prompts) == 2  # once, not in a loop


def test_a_good_answer_is_not_asked_again(monkeypatch):
    p = Scripted(RIGHT)
    assert _ask(p).output.grounding_status == Status.SUPPORTED and len(p.prompts) == 1
    monkeypatch.setenv("CONTRACTLENS_CORRECT_ANSWERS", "off")
    p = Scripted(WRONG)
    assert _ask(p).output.grounding_status == Status.UNSUPPORTED and len(p.prompts) == 1


@pytest.mark.parametrize("printed", ["the 16t h day of May, 2017", "May 16t h, 2017", "16 th day of May 2017"])
def test_split_ordinals_are_read_as_dates(printed):
    assert [d[2] for d in find_dates(f"made as of {printed}, by")] == ["2017-05-16"]
    span = _bundle(f"This Agreement is made as of {printed}, by and among").evidence_spans[0]
    claim = GroundedClaim(claim_id="c", text="This Agreement is made as of May 16, 2017.", evidence_ids=["E1"])
    assert ClaimVerifier.verify_all_claims(claims=[claim], evidence_map={"E1": span}).results[0].is_supported
    wrong = GroundedClaim(claim_id="c", text="This Agreement is made as of May 17, 2017.", evidence_ids=["E1"])
    assert not ClaimVerifier.verify_all_claims(claims=[wrong], evidence_map={"E1": span}).results[0].is_supported


OPENING = 'This Agreement ("Agreement") is made effective March 22, 2018, by and between Acme and Beta.'
START = "3. Term: This Agreement shall commence on March 15, 2018 and will expire on March 14, 2020."


def test_the_dates_of_the_contract_itself_are_found():
    blocks = [_block(OPENING), _block(START, 2, "b2"),
              _block("The services under the Lease dated June 1, 2011 end on May 1, 2012. Ratio 3/4/11.", 2, "b3"),
              _block("By: /s/ A. Smith  Title: CEO  Date: 3/28/18", 5, "b4")]
    assert [(d.kind, d.iso) for d in differing_dates(blocks)] == [
        ("opening", "2018-03-22"), ("start", "2018-03-15"), ("signed", "2018-03-28")]
    assert differing_dates(blocks[:1]) == []
    other = _block('This Schedule is made under that certain Master Agreement dated November 5, 2010.')
    assert differing_dates([other, blocks[1]]) == []


def test_a_date_question_gets_every_date_and_others_do_not():
    doc = N(document_id="d", filename="a.pdf", get_all_blocks=lambda include_noise=True: [_block(OPENING), _block(START, 2, "b2")])
    p = Scripted("The agreement starts on March 15, 2018 [E2]. It is dated March 22, 2018 [E1].")
    res = _ask(p, "When does this agreement take effect?", OPENING, {"d": doc})
    assert "more than one date" in p.prompts[0] and "March 15, 2018" in p.prompts[0]
    assert res.output.grounding_status == Status.SUPPORTED
    p = Scripted(RIGHT)
    _ask(p, documents={"d": doc})
    assert "more than one date" not in p.prompts[0]


@pytest.mark.parametrize("query, wanted", [
    ("What is the date of this agreement?", True), ("When was it signed?", True), ("What is the effective date?", True),
    ("When is payment due?", False), ("When does this agreement expire?", False), ("What notice must be given?", False)])
def test_which_questions_ask_for_the_agreement_date(query, wanted):
    assert asks_for_agreement_date(query) is wanted


def test_a_signature_date_in_a_block_of_its_own_is_found():
    blocks = [_block("Addendum Effective Date March 3, 2011"), _block("By: /s/ S. Grimes By: /s/ C. Torrence", 1, "b2"),
              _block("Name: S. Grimes Name: C. Torrence", 1, "b3"), _block("Date: 3/4/11 Date: 3/3/11", 2, "b4")]
    found = differing_dates(blocks)
    assert [(d.kind, d.iso) for d in found] == [("effective", "2011-03-03"), ("signed", "2011-03-04")]
    assert "S. Grimes" in found[1].excerpt


@pytest.mark.parametrize("answer, status", [
    ("**May 3, 2006** is the date of this agreement [E1].", Status.SUPPORTED),
    ("**May 4, 2006** is the date of this agreement [E1].", Status.UNSUPPORTED)])
def test_a_short_date_answer_counts_as_checked_only_with_the_right_date(answer, status):
    res = _ask(Scripted(answer, answer), "What is the date?", "THIS LEASE made as of May 3, 2006, between Acme and Beta.")
    assert res.output.grounding_status == status
