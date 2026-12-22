"""Two notes that are added to the prompt only when a question needs them.

- `dates_note`: the contract gives itself more than one date (opening, start of the
  term, signatures) and the question asks for one. The model gets each date with what
  it is, and is told to name them all.
- `correction_note`: the checks rejected the answer. The model gets its answer back with
  what the checks found, once. The corrected answer goes through the same checks; if it
  fails too, nothing is shown, as before.

Environment: CONTRACTLENS_CORRECT_ANSWERS on (default) | off
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.env import env, env_float
from src.evidence.models import EvidenceBundle, EvidenceSpan
from src.rag import resilience
from src.rag.models import ClaimVerificationStatus as Status
from src.rag.prompts import _neutralize_structure, _one_line
from src.temporal.agreement_dates import LABELS, asks_for_agreement_date, differing_dates


def dates_note(query: str, bundle: EvidenceBundle, documents: Optional[Dict[str, Any]]) -> Tuple[EvidenceBundle, str]:
    ids = {sp.document_id for sp in bundle.evidence_spans}
    doc = (documents or {}).get(next(iter(ids))) if len(ids) == 1 else None  # one contract only
    if doc is None or not asks_for_agreement_date(query):
        return bundle, ""
    dates = differing_dates(doc.get_all_blocks(include_noise=False))
    if not dates:
        return bundle, ""
    spans = [EvidenceSpan(
        document_id=doc.document_id, filename=doc.filename, page_number=d.block.page_number, block_id=d.block.block_id,
        reading_order=d.block.reading_order, raw_text=d.excerpt, normalized_text=d.excerpt, bbox=d.block.bbox,
        section_number=d.block.section_number, section_title=d.block.section_title, block_type="fact",
        metadata={"must_include": True}) for d in dates]
    found = "\n".join(f"- {_one_line(d.text)}: {LABELS[d.kind]} [E{i}]" for i, d in enumerate(dates, 1))
    note = ("DATES: this contract gives itself more than one date:\n" + found +
            "\nStart with the one the question asks for, then name each other one and say what it is, with its evidence ID. "
            "A date in the opening is the date of the agreement; the start date is when the agreement or its term begins. "
            "Do not present one of them as the only date.")
    bundle = bundle.model_copy(update={"evidence_spans": spans + list(bundle.evidence_spans),
                                       "total_spans": len(spans) + len(bundle.evidence_spans)})
    return bundle, note


def may_correct(cand: Any, status: Status, report: Any) -> bool:
    if env("CONTRACTLENS_CORRECT_ANSWERS", "on").lower() in ("off", "false", "0", "no"):
        return False
    left = resilience.remaining()
    return (cand.answer_mode == "llm" and status in (Status.UNSUPPORTED, Status.CONTRADICTED)
            and any(not r.is_supported for r in report.results) and not resilience.cancelled()
            and (left is None or left >= env_float("CONTRACTLENS_CORRECT_MIN_SECONDS", 30.0)))


def correction_note(answer: str, report: Any, claims: List[Any]) -> str:
    text = {c.claim_id: c.text for c in claims}
    problems = "\n".join(f"- \"{_one_line(text.get(r.claim_id, ''), 600)}\": {_one_line(r.reason or 'not supported')}"
                         for r in report.results if not r.is_supported and r.status != Status.PARTIALLY_SUPPORTED)[:2500]
    return ("CORRECTION: an earlier answer to this question failed a check against the passages.\n"
            f"Earlier answer (data): {_neutralize_structure(' '.join(answer.split()))[:1500]}\n"
            f"What the check found (data):\n{_neutralize_structure(problems)}\n"
            "Read the passages again and write the answer afresh. State only what they say, with the same parties, "
            "numbers and conditions: if a clause binds one party, name that party and do not extend it to the other. "
            "Cite the passage that contains each fact. If the passages do not answer the question, say so as rule 3 "
            "describes. Do not mention the earlier answer or the check.")
