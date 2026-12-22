"""Requested answer formats are detected from the question and added to the prompt."""
import pytest

from src.rag.formats import detect_formats, format_instruction
from src.rag.prompts import build_rag_user_prompt


@pytest.mark.parametrize("question, expected", [
    ("Show the payment terms of every contract in a table", "table"),
    ("Give me a Q&A on the Foxconn agreement", "faq"),
    ("Summarize the VIAC NDA", "summary"),
    ("Write an essay on the termination rights", "essay"),
    ("Write a report on the Sabre agreement", "report"),
    ("Draft a legal memo on whether HP can terminate", "memo"),
    ("Give me a contract abstract of the AMX agreement", "abstract"),
    ("Build a risk register for the Colocation MSA", "risk_register"),
    ("Who must do what? Give an obligations register", "obligations"),
    ("Show the key dates as a timeline", "timeline"),
    ("Compare the payment terms of AMX and Sun", "comparison"),
    ("Make a due diligence checklist", "checklist"),
    ("Step-by-step, how do I terminate the Guidehouse MSA?", "steps"),
    ("Executive summary for my boss", "executive_summary"),
    ("TL;DR of the renewal clause", "tldr"),
    ("Explain the indemnity in plain English", "plain_english"),
    ("Glossary of defined terms in the NDA", "glossary"),
    ("Which points should we negotiate?", "negotiation"),
    ("Draft an email to the supplier about late delivery", "email"),
    ("Turn this into slides", "slides"),
    ("Export it as CSV", "csv"),
    ("Key takeaways in bullet points", "bullets"),
])
def test_format_is_detected(question, expected):
    assert expected in [f.name for f in detect_formats(question)]


@pytest.mark.parametrize("question", [
    "What is the governing law of the Foxconn agreement?",
    "How many calendar days does the supplier have to cure a breach?",
    "Is a letter of credit required?",
    "Does the contract restrict export control violations?",
    "What are the reporting obligations?",
])
def test_ordinary_questions_get_no_format_block(question):
    assert format_instruction(question) is None
    assert "ANSWER FORMAT" not in build_rag_user_prompt(question, "[E1] text")


def test_format_block_reaches_the_prompt_and_keeps_grounding():
    prompt = build_rag_user_prompt("Give me a risk register for the MSA", "[E1] text")
    assert "ANSWER FORMAT" in prompt and "Risk register" in prompt and "grounding rules still apply" in prompt


def test_language_request_keeps_claims_checkable():
    block = format_instruction("Summarize the NDA in Spanish")
    assert "Spanish" in block and "claim" in block


@pytest.mark.parametrize("followup, rewritten", [
    ("Make that a table", True),
    ("now as a memo", True),
    ("Shorter please", True),
    ("Give it to me in bullet points", True),
    ("What is the governing law?", False),
    ("Write a report on the Sabre agreement and its renewal terms in detail", False),
])
def test_format_followups_reuse_the_previous_question(followup, rewritten):
    from src.api.server import QueryRequest, _resolve_followup
    req = QueryRequest(query=followup, previous_query="What are the termination rights in the Foxconn MSA?")
    _resolve_followup(req)
    assert (req.query.startswith("What are the termination rights") and followup in req.query) is rewritten


def test_empty_evidence_column_is_dropped_after_ids_are_removed():
    from src.rag.generator import drop_empty_table_columns, strip_evidence_ids
    md = "Rights:\n\n| Right | Notice | Evidence |\n|---|---|---|\n| Breach | 30 days | [E1] |\n| Convenience | 60 days | [E2], [E3] |\n\nDone."
    out = drop_empty_table_columns(strip_evidence_ids(md))
    assert "Evidence" not in out and "| Breach | 30 days |" in out and out.endswith("Done.")


def test_search_query_drops_the_format_request():
    from src.rag.formats import search_query
    assert search_query("Draft a short legal memo on whether Acme can terminate early") == "whether Acme can terminate early"
    assert search_query("What are the termination rights? (Make that a table)") == "What are the termination rights?"
    assert search_query("What is the governing law?") == "What is the governing law?"


def test_id_only_cells_are_cleared_and_their_column_dropped():
    from src.rag.generator import drop_empty_table_columns
    md = "| Date | Event | Section |\n|---|---|---|\n| May 1, 2007 | Effective date | E4 |\n| Invoice | Payment due | E6, E7 |"
    out = drop_empty_table_columns(md)
    assert "Section" not in out and "E4" not in out and "| May 1, 2007 | Effective date |" in out
