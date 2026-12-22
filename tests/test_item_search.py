"""A question that lists items gets each one looked up, and each "not stated" checked."""
import json
import time
from types import SimpleNamespace as N

from src.agent.tools import BuildGroundedAnswerArgs, BuildGroundedAnswerTool
from src.evidence.models import EvidenceBundle, EvidenceSpan
from src.models.canonical import BoundingBox
from src.rag.generator import BaseLLMProvider, GroundedAnswerGenerator
from src.rag.items import Lookup, _unstated, items_note
from src.rag.models import ClaimVerificationStatus as Status
from src.retrieval.clause_finder import ITEMS, asked_items, find_clauses

BOX = BoundingBox(x0=0, y0=0, x1=1, y1=1)
BY_KEY = {i.key: i for i in ITEMS}
TERM = "2. Term. The term of this Agreement shall be five (5) years from the date first written above."
LAW = "9. This Agreement shall be governed by and construed in accordance with\nthe laws of the State of Ohio."
ASSIGN = "7. Neither party may assign this Agreement without the prior written consent of the other."
FILLER = " The parties have read this section and initialled the page on which it is printed." * 9
QUESTION = "Make a table of the term, governing law and assignment of this agreement."


def _block(text, n):
    return N(raw_text=text, normalized_text=text, page_number=n, block_id=f"b{n}", reading_order=n, bbox=BOX,
             section_number=None, section_title=None)


def _doc(doc_id, *texts):
    blocks = [_block(t, n) for n, t in enumerate(texts, 1)]
    return N(document_id=doc_id, filename=f"{doc_id}.pdf", get_all_blocks=lambda include_noise=True: blocks)


def _bundle(*doc_ids):
    spans = [EvidenceSpan(document_id=d, filename=f"{d}.pdf", page_number=1, block_id="x", reading_order=0, bbox=BOX,
                          raw_text="Some other passage.", normalized_text="Some other passage.") for d in doc_ids]
    return EvidenceBundle(query="q", retrieved_chunks=[], evidence_spans=spans, citations=[], validation_reports=[],
                          is_fully_valid=True, total_spans=len(spans), valid_citations_count=0)


class Scripted(BaseLLMProvider):
    is_live, name = True, "scripted"

    def __init__(self, *answers, quote="This Agreement shall be governed by and construed in accordance with the laws of the State of Ohio"):
        self.answers, self.quote, self.prompts, self.checks = list(answers), quote, [], 0

    def generate(self, system_prompt, user_prompt, purpose="answer", **kwargs):
        if "QUESTIONS:" in user_prompt:
            self.checks += 1
            return json.dumps({"items": [{"id": "Q1", "stated": True, "passage": "E2", "quote": self.quote}]})
        if purpose == "judge":
            ids = [x.split()[0] for x in user_prompt.split("STATEMENTS:")[1].splitlines() if x.startswith("S")]
            return json.dumps({"verdicts": [{"id": i, "verdict": "supported"} for i in ids],
                               "answers_question": True, "unsupported_content": False})
        self.prompts.append(user_prompt)
        return json.dumps({"answer": self.answers.pop(0)})


def _table(law):
    return ("| Term | Detail |\n|---|---|\n| Term | The term of this Agreement is five (5) years [E1] |\n"
            f"| Governing law | {law} |\n| Assignment | Neither party may assign this Agreement without prior written consent [E3] |")


def _ask(provider):
    tool = BuildGroundedAnswerTool(GroundedAnswerGenerator(provider))
    return tool.execute(BuildGroundedAnswerArgs(query=QUESTION, evidence_bundle=_bundle("a")),
                        N(documents={"a": _doc("a", TERM + FILLER, LAW + FILLER, ASSIGN + FILLER)}))


def test_items_are_read_from_the_question_in_order():
    keys = [i.key for i in asked_items("Compare the term, renewal, governing law and termination without cause of these agreements.")]
    assert keys == ["term", "renewal", "law", "convenience"]
    assert asked_items("Summarise this contract.") == []


def test_a_clause_split_over_blocks_is_found_from_its_first_word():
    blocks = [_block("8. Notices go to the address above.", 1), _block("This Agreement and all rights under it shall be", 2),
              _block("governed by the laws of the State of Ohio.", 3)]
    found = find_clauses(blocks, BY_KEY["law"])[0]
    assert "This Agreement and all rights" in found.excerpt and "State of Ohio" in found.excerpt


def test_the_finder_stays_fast_on_awkward_text():
    text = "A1. " * 4000 + "TERM " * 400 + "1.1.1. " * 3000
    started = time.perf_counter()
    for item in ITEMS:
        find_clauses([_block(text, 1)], item)
    assert time.perf_counter() - started < 5


def test_each_item_gets_its_passage_for_each_contract():
    docs = {"a": _doc("a", TERM, LAW, ASSIGN), "b": _doc("b", LAW.replace("Ohio", "Iowa"))}
    bundle, note, look = items_note(QUESTION, _bundle("a", "b"), docs)
    assert look.found[("law", "a")] and look.found[("law", "b")] and look.found[("law", "a")] != look.found[("law", "b")]
    assert "term and expiry, b.pdf: nothing found" in note
    assert any("Iowa" in s.raw_text for s in bundle.evidence_spans)


def test_a_single_subject_and_a_whole_collection_are_left_alone():
    docs = {k: _doc(k, TERM, LAW) for k in "abcde"}
    assert items_note("What is the governing law?", _bundle("a"), docs)[2] is None
    assert items_note(QUESTION, _bundle(*"abcde"), docs)[2] is None


def test_a_wrong_not_stated_is_filled_in():
    p = Scripted(_table("Not stated"), _table("Laws of the State of Ohio [E2]"))
    res = _ask(p)
    assert "Ohio" in res.output.answer_text and res.metadata["corrected_after_check"]
    assert "State of Ohio" in p.prompts[1].split("CHECK:")[1]
    assert res.output.grounding_status == Status.SUPPORTED


def test_a_quote_that_is_not_in_the_contract_does_not_count():
    p = Scripted(_table("Not stated"), quote="This Agreement is governed by the laws of the State of Texas")
    res = _ask(p)
    assert "Not stated" in res.output.answer_text and p.checks == 1 and len(p.prompts) == 1


def test_a_complete_answer_costs_no_extra_check():
    p = Scripted(_table("Laws of the State of Ohio [E2]"))
    _ask(p)
    assert p.checks == 0 and len(p.prompts) == 1


def test_a_comparison_row_counts_the_contracts_it_covers():
    look = Lookup(items=[BY_KEY["law"], BY_KEY["renewal"]], names={"a": "a.pdf", "b": "b.pdf"})
    table = "| Item | A | B |\n|---|---|---|\n| Governing law | Ohio | Not stated |\n| Renewal | \u2014 | None |"
    assert _unstated(table, look) == {"law": 1, "renewal": 0}


def test_the_passage_numbers_in_the_note_are_the_ones_in_the_prompt():
    from src.rag.prompts import format_evidence_for_prompt
    docs = {"a": _doc("a", TERM + FILLER, LAW + FILLER, ASSIGN + FILLER),
            "b": _doc("b", ASSIGN + FILLER, LAW.replace("Ohio", "Iowa") + FILLER, TERM + FILLER)}
    bundle, _, look = items_note(QUESTION, _bundle("a", "b"), docs)
    _, given = format_evidence_for_prompt(bundle, query=QUESTION)
    word = {"term": "five (5) years", "law": "governed by", "assignment": "may assign"}
    for (key, doc_id), ids in look.found.items():
        assert ids and word[key] in given[ids[0]].raw_text and given[ids[0]].document_id == doc_id


def test_numbers_in_a_file_name_are_not_facts_about_the_contract():
    from src.rag.models import GroundedClaim
    from src.rag.verifier import ClaimVerifier
    span = EvidenceSpan(document_id="a", filename="2019 Lease 07.pdf", page_number=1, block_id="x", reading_order=0, bbox=BOX,
                        raw_text=LAW, normalized_text=LAW)
    def status(text):
        claim = GroundedClaim(claim_id="c", text=text, evidence_ids=["E1"])
        return ClaimVerifier.verify_all_claims(claims=[claim], evidence_map={"E1": span}).results[0].status
    assert status("Governing law; 2019 Lease 07: governed by the laws of the State of Ohio") == Status.SUPPORTED
    assert status("Governing law; 2019 Lease 07: governed by the laws of the State of Ohio since 2021") == Status.UNSUPPORTED


def test_table_rows_are_checked_for_what_they_say():
    from src.rag.generator import claims_from_answer
    one = claims_from_answer("| Item | Detail | Section |\n|---|---|---|\n| Law | Ohio law [E1] | Section 9 [E1] |\n"
                             "| Renewal | No renewal provision appears in the sections that were searched [E2] | Section 4 |")
    assert [(c.text, c.evidence_ids) for c in one] == [("Law; Ohio law", ["E1"])]
    two = claims_from_answer("| Item | A | B |\n|---|---|---|\n| Law | Ohio [E1] | Iowa [E2] |\n| Term | Not stated | 2 years [E3] |")
    assert [(c.text, c.evidence_ids) for c in two] == [("Law; A: Ohio", ["E1"]), ("Law; B: Iowa", ["E2"]), ("Term; B: 2 years", ["E3"])]


def test_a_real_restriction_is_not_a_gap():
    from src.rag.items import is_gap
    assert not is_gap("No assignment without consent") and not is_gap("No liability for lost profits")
    assert is_gap("Not stated") and is_gap("No liability cap") and is_gap("\u2014")


def test_the_meaning_check_reads_long_statements_in_full():
    from src.rag.judge import build_judge_prompt
    from src.rag.models import GroundedClaim
    text = "PrimeCall may terminate " + "after a further condition is met " * 12 + "on thirty days' notice"
    assert "thirty days' notice" in build_judge_prompt("q", "a", [GroundedClaim(claim_id="c", text=text, evidence_ids=[])], {})


def test_a_difference_between_two_contracts_is_not_a_contradiction():
    from src.rag.models import GroundedClaim
    from src.rag.verifier import ClaimVerifier, apply_judge
    def spans(second):
        texts = {"E1": ("a", "The term is three years."), "E2": (second, "This Agreement shall automatically renew for twelve months.")}
        return {e: EvidenceSpan(document_id=d, filename=f"{d}.pdf", page_number=1, block_id=e, reading_order=0, bbox=BOX,
                                raw_text=t, normalized_text=t) for e, (d, t) in texts.items()}
    def status(second):
        claims = [GroundedClaim(claim_id="c", text="A has no automatic renewal, while B will automatically renew.", evidence_ids=["E1", "E2"])]
        ev = spans(second)
        return apply_judge(claims, ClaimVerifier.verify_all_claims(claims=claims, evidence_map=ev), {"c": "supported"}, {}, ev).results[0].status
    assert status("b") == Status.PARTIALLY_SUPPORTED and status("a") == Status.CONTRADICTED


def test_words_that_only_describe_the_contract_are_not_a_list():
    docs = {"a": _doc("a", TERM, LAW, ASSIGN), "b": _doc("b", TERM, LAW)}
    one = 'In the agreement with Acme together with its successors and assigns, if any, "Lessor": does either party have the right to audit the books?'
    assert items_note(one, _bundle("a"), docs)[2] is None
    assert items_note("Which law governs the agreement, and who are the parties?", _bundle("a", "b"), docs)[2] is None
    assert items_note("Compare the governing law of these two agreements.", _bundle("a", "b"), docs)[2] is not None
    assert items_note("What are the parties, the term and the governing law?", _bundle("a"), docs)[2] is not None


def test_a_passage_id_used_as_the_subject_is_replaced_by_words():
    from src.rag.generator import strip_evidence_ids
    assert strip_evidence_ids("It is with Acme, Inc. [E3] states that the term is a year [E3].") == \
        "It is with Acme, Inc. The contract states that the term is a year."
