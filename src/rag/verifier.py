"""Deterministic Claim and Evidence Verification Engine for ContractLens.

Independently assesses factual claims against cited EvidenceSpan source text without trusting
model-provided assertions.

Checks:
1. Layer 1: Citation existence and validity in the EvidenceBundle.
2. Layer 2: Deterministic lexical & structured factual alignment:
   - Key numeric/term match (e.g. Net 30, $2,000,000, Delaware, 30 days).
   - Negation & contradiction detection ('not', 'never', 'no automatic renewal').
   - Modality checks ('may' vs 'shall'/'must').
   - Date precision.
3. Layer 3: Contradiction & amendment override handling.
"""

import re
from typing import List, Dict, Tuple, Set, Optional

from src.evidence.models import EvidenceSpan, EvidenceCitation, EvidenceBundle
from src.rag.models import (
    GroundedClaim,
    VerificationResult,
    VerificationReport,
    ClaimVerificationStatus,
)


# --- Sentence structure helpers ---------------------------------------------------------
_MODAL = re.compile(
    r"\b(shall|must|will|may|agrees?\s+to|is\s+required\s+to|are\s+required\s+to|is\s+responsible\s+for|"
    r"are\s+responsible\s+for|has\s+the\s+right\s+to|is\s+obligated\s+to|is\s+entitled\s+to)\b",
    re.IGNORECASE)
_NEG_NEAR_MODAL = re.compile(r"\b(?:not|never|no\s+longer)\b|\bn't\b")
_ROLE_WORDS = {"customer", "client", "buyer", "purchaser", "licensee", "lessee", "tenant", "borrower",
               "supplier", "vendor", "provider", "seller", "licensor", "lessor", "landlord", "lender",
               "contractor", "consultant", "company", "distributor", "manufacturer", "employer", "employee",
               "recipient", "discloser", "disclosing", "receiving"}
_MUTUAL = re.compile(r"\b(either|each|both|neither|any)\s+part(y|ies)\b|\bthe\s+parties\b", re.IGNORECASE)
_ACTOR_STOP = {"the", "this", "that", "such", "its", "his", "her", "their", "under", "agreement", "contract",
               "section", "upon", "after", "before", "within", "each", "all", "any", "which", "who", "and",
               "inc", "llc", "corp", "corporation", "ltd", "limited", "party", "parties", "also", "only", "then",
               # document-structure words: "Article 27 hereof" names no party
               "article", "clause", "schedule", "exhibit", "annex", "appendix", "paragraph", "subsection",
               "addendum", "amendment", "attachment", "term", "initial", "renewal"}
_STEM_STOP = {"the", "and", "that", "this", "with", "for", "are", "was", "were", "been", "have", "has", "had",
              "shall", "must", "will", "may", "not", "any", "all", "such", "its", "from", "upon", "under"}
_UNIT = r"(days?|business\s+days?|months?|years?|weeks?|hours?|%|percent)"
_WORDNUM = r"((?:[a-z]+[\s-]){0,3}[a-z]+)"


def _split_clause(sentence: str) -> Optional[Tuple[str, bool, str]]:
    """(subject, negated, predicate) of a sentence with a modal verb, else None."""
    m = _MODAL.search(sentence)
    if not m:
        return None
    subject = sentence[:m.start()]
    after = sentence[m.end():]
    negated = bool(_NEG_NEAR_MODAL.search(after[:12])) or bool(re.search(r"\bno\s+\w+\s*$", subject.strip().lower()))
    return subject, negated, after


# A number, also as an ordinal ("the 1st of March" holds 1) or in a filled-in blank
# ("(____30____) days": underscores count as separators, unlike in a \b boundary).
# A comma joins digits only in groups of three: "2,000,000" is one number, "May 3,2006" is two.
_NUMBER = re.compile(r"(?<![0-9A-Za-z])(\d+(?:,\d{3}(?!\d))*(?:\.\d+)?)(?:st|nd|rd|th)?(?![0-9A-Za-z])", re.IGNORECASE)
# "Section 11(b)", "§ 4.2", "Article 7", "clause 3": a citation of where the text is, not
# a fact the clause text has to contain (chunks often start below their heading).
_SECTION_REF = re.compile(r"(?:\bsections?|\bsec\.|§+|\barticles?|\bclauses?|\bparagraphs?|\bschedules?|\bexhibits?|\bannex(?:es)?)"
                          r"\s*\d+(?:\.\d+)*(?:\s*\([a-z0-9]+\))*", re.IGNORECASE)
# A claim that only says what the contract does not state is a note, not a fact to check.
_NOT_STATED = re.compile(r"\b(?:does|do|did)\s+not\s+(?:establish|state|specify|address|mention|say|set\s+out|provide\s+for)\b"
                         r"|\bis\s+not\s+(?:stated|specified|addressed|established)\b|\bnot\s+established\b", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r"[,;:(]|\b(?:that|which|provided|except|unless|and|or|but|whereas)\b", re.IGNORECASE)


def _modal_clauses(sentence: str) -> List[Tuple[str, bool, str]]:
    """Every (subject, negated, predicate) in a sentence, one per modal verb.

    "X may not use the data ..., provided that X shall give notice ..." holds two
    clauses with opposite polarity; reading only the first modal made the notice
    duty look negated."""
    found = list(_MODAL.finditer(sentence))
    out: List[Tuple[str, bool, str]] = []
    for idx, m in enumerate(found):
        before = sentence[:m.start()]
        cuts = list(_CLAUSE_BREAK.finditer(before))
        subject = before[cuts[-1].end():] if cuts and idx > 0 else before
        end = found[idx + 1].start() if idx + 1 < len(found) else len(sentence)
        after = sentence[m.end():end]
        negated = bool(_NEG_NEAR_MODAL.search(after[:12])) or bool(re.search(r"\bno\s+\w+\s*$", subject.strip().lower()))
        out.append((subject, negated, after))
    return out


def _citation(s: EvidenceSpan) -> EvidenceCitation:
    return EvidenceCitation(
        document_id=s.document_id,
        filename=s.filename,
        page_number=s.page_number,
        block_id=s.block_id,
        bbox=s.bbox,
        section_number=s.section_number,
        section_title=s.section_title,
        is_valid=True,
        source_chunk_id=s.metadata.get("source_chunk_id"),
        snippet=s.raw_text or s.normalized_text,
    )


def without_gap_notes(claims: List[GroundedClaim]) -> List[GroundedClaim]:
    """Leave out claims that only note what a contract does not say, when there are real
    ones to check: an honest "no currency is stated" should not count against an answer."""
    facts = [c for c in claims if not _NOT_STATED.search(c.text or "")]
    return facts or claims


def _plain_number(n: str) -> str:
    n = n.replace(",", "")
    return (n.rstrip("0").rstrip(".") if "." in n else n) or "0"


_CONDITIONAL = re.compile(r"\b(?:without|unless|until|except)\b", re.IGNORECASE)
_CONSENT = re.compile(r"\b(?:approv\w*|consent\w*|permission|agreement|authori[sz]\w*|notice|before|prior|only)\b", re.IGNORECASE)
# Checks that compare wording, not facts: a reader can tell "shall not X without approval"
# from a contradiction where word matching cannot.
_WORDING_CHECKS = ("Polarity mismatch", "Party mismatch", "Modality mismatch")

_NOT_ACTORS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
               "october", "november", "december", "effective", "upon", "if", "in", "notwithstanding",
               "pursuant", "subject", "except", "following", "prior", "during", "for", "where", "when",
               "unless", "provided", "after", "before", "on", "as", "at", "by", "to", "with"}


def _actors(subject: str, context: str = "") -> Set[str]:
    """Role words and proper names that identify who the subject is.

    Only the main clause counts ("Effective June 1, 2005, invoices must ..." -> "invoices").
    A capitalised first word is a name only if it is capitalised elsewhere too, since every
    sentence starts with a capital ("Invoices must ...").
    """
    main = subject.split(",")[-1]
    words = re.findall(r"[A-Za-z][A-Za-z&'\-]+", main)
    out = set()
    for i, w in enumerate(words):
        lw = w.lower().strip("'")
        lw = lw[:-2] if lw.endswith("'s") else lw
        if lw in _ROLE_WORDS:
            out.add(lw)
        elif w[0].isupper() and len(lw) >= 3 and lw not in _ACTOR_STOP and lw not in _NOT_ACTORS:
            if i > 0 or re.search(rf"(?<![.;:]\s)(?<!^)\b{re.escape(w)}\b", context):
                out.add(lw)
    return out


def _stems(text: str) -> Set[str]:
    return {w[:6] for w in re.findall(r"\b[a-z]{3,}\b", text.lower()) if w not in _STEM_STOP}


def _sentences(text: str) -> List[str]:
    return [x for x in re.split(r"(?<=[.;:])\s+", text or "") if x.strip()]


def _num_key(value) -> str:
    """Exact number as text: 1.5 stays "1.5" (not 1), and 1.50 equals 1.5."""
    from decimal import Decimal
    d = Decimal(str(value)).normalize()
    return format(d, "f")


def _quantities(text: str) -> Set[Tuple[str, str]]:
    """(number, unit) pairs such as ("30", 'day'), reading "thirty (30) days" and "thirty days".
    Numbers keep their decimals, so "1.5%" does not match "1%"."""
    from src.temporal.engine import words_to_int
    # Blanks filled in by hand in filed contracts: "(______30________) days" -> "(30) days"
    low = re.sub(r"_+", " ", (text or "").lower())
    out: Set[Tuple[str, str]] = set()

    def unit_key(u: str) -> str:
        u = u.replace("business ", "")
        return "%" if u in ("%", "percent") else u.rstrip("s")

    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*\)?\s*" + _UNIT, low):
        try:
            out.add((_num_key(m.group(1)), unit_key(m.group(2))))
        except (ValueError, ArithmeticError):
            pass
    for m in re.finditer(r"\b" + _WORDNUM + r"\s+" + _UNIT + r"\b", low):
        words = re.split(r"[\s-]+", m.group(1))
        for i in range(len(words)):
            n = words_to_int(" ".join(words[i:]))
            if n is not None:
                out.add((_num_key(n), unit_key(m.group(2))))
                break
    return out


class ClaimVerifier:
    """Independent deterministic auditor verifying that evidence actually supports factual claims."""

    # Modality and negation indicators
    NEGATION_WORDS = {"not", "never", "neither", "nor", "none", "no", "without"}
    MANDATORY_WORDS = {"shall", "must", "will", "required", "agrees to"}
    PERMISSIVE_WORDS = {"may", "permitted", "option", "discretion"}

    @staticmethod
    def _same_polarity_nearby(spans, stems, negated: bool, best: float) -> bool:
        """Another clause describes the action almost as well and agrees with the claim."""
        for sp in spans:
            for sent in _sentences(sp.raw_text or sp.normalized_text or ""):
                for _, neg, pred in _modal_clauses(sent):
                    if neg == negated and len(stems & _stems(pred)) / len(stems) >= max(0.5, best * 0.85):
                        return True
        return False

    @classmethod
    def verify_claim(
        cls,
        claim: GroundedClaim,
        evidence_map: Dict[str, EvidenceSpan],
    ) -> VerificationResult:
        """Independently verify whether cited evidence supports a specific claim."""
        if _NOT_STATED.search(claim.text or ""):
            # e.g. "The contract does not establish whether Party A may assign it." Checked
            # as a fact it looks like a contradiction of the clause it cites (it once hid a
            # correct answer); it is reported as a gap instead.
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.INSUFFICIENT_EVIDENCE,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason="States what the contract does not establish; not a checkable fact.",
                confidence=1.0,
            )
        # Check 1: Did the claim cite any evidence?
        if not claim.evidence_ids:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.INSUFFICIENT_EVIDENCE,
                evidence_ids=[],
                is_supported=False,
                reason="Claim made without citing any supporting evidence ID.",
                confidence=1.0,
            )

        # Check 2: Do cited evidence IDs exist in the EvidenceBundle?
        missing_eids = [eid for eid in claim.evidence_ids if eid not in evidence_map]
        if missing_eids:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.UNSUPPORTED,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason=f"Claim cited non-existent evidence IDs: {missing_eids}.",
                confidence=1.0,
            )

        # Retrieve referenced spans
        spans = [evidence_map[eid] for eid in claim.evidence_ids]
        combined_source_text = " ".join(s.raw_text for s in spans)
        combined_norm_text = " ".join(s.normalized_text or s.raw_text for s in spans).lower()

        claim_text = claim.text.strip()
        for name in {sp.filename for sp in spans if sp.filename}:
            # "Renewal; Acme Lease.pdf: renews yearly": the column title is not part of the statement.
            stem = re.sub(r"\.\w{2,4}$", "", name)
            claim_text = re.sub(r"(?<=; )" + re.escape(stem) + r"(?:\.\w{2,4})?:\s*", "", claim_text, flags=re.I)
        claim_norm = claim_text.lower()

        # Check 3: Negation Contradiction Check
        # If claim asserts positive renewal but evidence contains 'no automatic renewal' or vice-versa
        claim_has_neg = any(re.search(rf"\b{w}\b", claim_norm) for w in cls.NEGATION_WORDS)
        evidence_has_neg = any(re.search(rf"\b{w}\b", combined_norm_text) for w in cls.NEGATION_WORDS)

        if "renew" in claim_norm and "renew" in combined_norm_text:
            if not claim_has_neg and re.search(r"\b(no\s+automatic\s+renewal|shall\s+not\s+(?:automatically\s+)?renew|without\s+(?:any\s+)?(?:automatic\s+)?renewal)\b", combined_norm_text):
                return VerificationResult(
                    claim_id=claim.claim_id,
                    status=ClaimVerificationStatus.CONTRADICTED,
                    evidence_ids=claim.evidence_ids,
                    is_supported=False,
                    reason="Contradiction: Claim asserts renewal, but evidence specifies no automatic renewal.",
                    confidence=1.0,
                )
            if claim_has_neg and re.search(r"\b(shall\s+automatically\s+renew|automatic\s+renewal)\b", combined_norm_text) and not re.search(r"\b(no\s+automatic\s+renewal|shall\s+not\s+renew)\b", combined_norm_text):
                if any(phrase in claim_norm for phrase in ["no renewal", "does not renew", "no automatic renewal", "will not renew"]):
                    return VerificationResult(
                        claim_id=claim.claim_id,
                        status=ClaimVerificationStatus.CONTRADICTED,
                        evidence_ids=claim.evidence_ids,
                        is_supported=False,
                        reason="Contradiction: Claim asserts non-renewal, but evidence establishes standard renewal.",
                        confidence=1.0,
                    )

        # Check 4: Numeric / Term Alignment (e.g. Net 30 vs Net 60, days, currency)
        # Extract numbers from claim
        own_text = _SECTION_REF.sub(" ", claim_text)
        for name in {sp.filename for sp in evidence_map.values() if sp.filename}:
            # A comparison names its columns after the files: "2019 Lease.pdf" states no year.
            stem = re.sub(r"\.\w{2,4}$", "", name)
            if len(stem) > 5 and re.search(r"\d", stem):
                own_text = re.sub(re.escape(stem) + r"(?:\.\w{2,4}\b)?", " ", own_text, flags=re.I)
        claim_numbers = set(_NUMBER.findall(own_text))
        # If claim asserts specific numbers (like '60' or '30' or '2,000,000'), they must appear in evidence
        if claim_numbers:
            evidence_numbers = set(_NUMBER.findall(combined_source_text))
            # "$1,000.00", "$1000" and "$1000.00" are one amount
            known = {_plain_number(n) for n in evidence_numbers}
            # A date holds its day and year however it is printed: "16t h day of May", "3/4/11"
            from src.temporal.dates import find_dates
            for _, _, iso in find_dates(combined_source_text, short_years=True):
                known |= {iso[:4], str(int(iso[8:]))}
            unsupported_numbers = {n for n in claim_numbers if _plain_number(n) not in known}
            if unsupported_numbers:
                return VerificationResult(
                    claim_id=claim.claim_id,
                    status=ClaimVerificationStatus.UNSUPPORTED,
                    evidence_ids=claim.evidence_ids,
                    is_supported=False,
                    reason=f"Numeric discrepancy: Claim asserts numbers {list(unsupported_numbers)} not found in cited evidence.",
                    confidence=1.0,
                )

        # Check 5: Modality check ('may' vs 'shall')
        claim_has_may = bool(re.search(r"\bmay\b", claim_norm))
        claim_has_shall = bool(re.search(r"\b(shall|must|required)\b", claim_norm))
        ev_has_shall = bool(re.search(r"\b(shall|must|required)\b", combined_norm_text))
        ev_has_may = bool(re.search(r"\bmay\b|\b(?:reserves?|has|have)\s+the\s+(?:right|option)\b|\bentitled\s+to\b"
                                    r"|\bat\s+(?:its|their)\s+(?:sole\s+)?(?:option|discretion)\b", combined_norm_text))

        # "must keep records, which Acme may examine" states a duty as well: no downgrade.
        if claim_has_may and not claim_has_shall and not ev_has_may and ev_has_shall:
            # Downgrading mandatory obligation to permissive
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason="Modality mismatch: Claim states 'may' (permissive) where contractual evidence specifies mandatory obligation ('shall/must').",
                confidence=0.9,
            )

        # Check 6: Quantities with units ("30 days", "thirty (30) days", "1.5%").
        claim_q = _quantities(claim_text)
        if claim_q:
            missing_q = claim_q - _quantities(combined_source_text)
            if missing_q:
                return VerificationResult(
                    claim_id=claim.claim_id,
                    status=ClaimVerificationStatus.UNSUPPORTED,
                    evidence_ids=claim.evidence_ids,
                    is_supported=False,
                    reason=f"Quantity not in cited evidence: {sorted(missing_q)}.",
                    confidence=1.0,
                )

        # Check 7: Who must do it, and whether they must or must not. Find the evidence
        # sentence describing the same action; a different actor (party swap) or the
        # opposite polarity contradicts the claim even when most words overlap.
        # A claim with several duties ("must do A and must not do B") is compared by its
        # first one, up to the next modal verb.
        claim_parts = next(iter(_modal_clauses(claim_text)), None)
        if claim_parts:
            c_subj, c_neg, c_pred = claim_parts
            c_actors, c_pred_stems = _actors(c_subj, claim_text + " " + combined_source_text), _stems(c_pred)
            best = None
            for sp in spans:
                for sent in _sentences(sp.raw_text or sp.normalized_text or ""):
                    if not c_pred_stems:
                        continue
                    for parts in _modal_clauses(sent):
                        overlap = len(c_pred_stems & _stems(parts[2])) / len(c_pred_stems)
                        if overlap >= 0.5 and (best is None or overlap > best[0]):
                            best = (overlap, parts, sent)
            if best is not None:
                e_subj, e_neg, _ = best[1]
                e_actors = _actors(e_subj, combined_source_text + " " + claim_text)
                mutual = bool(_MUTUAL.search(e_subj)) or bool(_MUTUAL.search(c_subj))
                if c_actors and e_actors and not mutual and not (c_actors & e_actors):
                    return VerificationResult(
                        claim_id=claim.claim_id,
                        status=ClaimVerificationStatus.CONTRADICTED,
                        evidence_ids=claim.evidence_ids,
                        is_supported=False,
                        reason=f"Party mismatch: the claim assigns this to {sorted(c_actors)}, the clause to {sorted(e_actors)}.",
                        confidence=0.9,
                    )
                # "must obtain approval before X" and "shall not X without approval" agree.
                conditional = bool(_CONDITIONAL.search(best[1][2] if e_neg else c_pred)) and bool(
                    _CONSENT.search(c_pred if e_neg else best[1][2]))
                if c_neg != e_neg and not conditional and not cls._same_polarity_nearby(spans, c_pred_stems, c_neg, best[0]):
                    return VerificationResult(
                        claim_id=claim.claim_id,
                        status=ClaimVerificationStatus.CONTRADICTED,
                        evidence_ids=claim.evidence_ids,
                        is_supported=False,
                        reason="Polarity mismatch: the claim and the cited clause disagree on 'not'.",
                        confidence=0.9,
                    )

        # Check 8: Keyword & Semantic Overlap
        # Extract meaningful content words (length >= 3, excluding stopwords and conversational filler)
        STOPWORDS = {
            "the", "and", "that", "this", "with", "for", "are", "was", "were", "been", "have", "has", "had",
            "contract", "agreement", "between", "entered", "into", "regarding", "specifies", "established",
            "establishing", "provides", "providing", "state", "states", "stated", "which", "what", "such",
            "their", "each", "both", "terms", "provisions", "following", "based", "evidence"
        }
        claim_tokens = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", claim_norm) if w not in STOPWORDS]
        if not claim_tokens:
            claim_tokens = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", claim_norm) if w not in {"the", "and", "that"}]
        if not claim_tokens:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.INSUFFICIENT_EVIDENCE,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason="Claim contains no substantive factual terms.",
                confidence=1.0,
            )

        def _stem(w: str) -> str:
            return w[:6] if len(w) > 6 else w

        claim_stems = {_stem(t) for t in claim_tokens}
        best_ratio = 0.0
        for sp in spans:
            sp_text = (sp.normalized_text or sp.raw_text or "").lower()
            sp_stems = {_stem(w) for w in re.findall(r"\b[a-zA-Z]{3,}\b", sp_text)}
            best_ratio = max(best_ratio, len(claim_stems & sp_stems) / max(1, len(claim_stems)))
        combined_stems = {_stem(w) for w in re.findall(r"\b[a-zA-Z]{3,}\b", combined_norm_text)}
        combined_ratio = len(claim_stems & combined_stems) / max(1, len(claim_stems))
        # A claim may legitimately combine two cited spans; weight the single best span higher.
        overlap_ratio = max(best_ratio, 0.85 * combined_ratio)

        # Construct resolved citations for supporting spans
        resolved_citations = [
            _citation(s)
            for s in spans
        ]

        if overlap_ratio >= 0.60:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.SUPPORTED,
                evidence_ids=claim.evidence_ids,
                is_supported=True,
                reason=f"Fully supported by cited evidence ({overlap_ratio*100:.1f}% factual term alignment).",
                resolved_citations=resolved_citations,
                confidence=min(1.0, overlap_ratio + 0.1),
            )
        elif overlap_ratio >= 0.35:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason=f"Partially supported: {overlap_ratio*100:.1f}% term overlap; some claim assertions lack direct textual evidence.",
                resolved_citations=resolved_citations,
                confidence=overlap_ratio,
            )
        else:
            return VerificationResult(
                claim_id=claim.claim_id,
                status=ClaimVerificationStatus.UNSUPPORTED,
                evidence_ids=claim.evidence_ids,
                is_supported=False,
                reason=f"Unsupported: Only {overlap_ratio*100:.1f}% term overlap with cited evidence.",
                resolved_citations=[],
                confidence=1.0 - overlap_ratio,
            )

    @classmethod
    def _recite(cls, claim: GroundedClaim, evidence_map: Dict[str, EvidenceSpan]) -> Optional[VerificationResult]:
        """The model sometimes states a fact correctly and cites the neighbouring passage.
        When exactly the same checks pass in full against another passage it was given
        from the same contract, the citation is corrected to that passage (the meaning
        check then reads the claim next to it). Otherwise None: the claim stays rejected."""
        docs = {evidence_map[e].document_id for e in claim.evidence_ids if e in evidence_map}
        for eid, span in evidence_map.items():
            if eid in claim.evidence_ids or span.document_id not in docs:
                continue
            res = cls.verify_claim(claim.model_copy(update={"evidence_ids": [eid]}), evidence_map)
            if res.status == ClaimVerificationStatus.SUPPORTED:
                claim.evidence_ids = [eid]
                return res
        return None

    @classmethod
    def verify_all_claims(
        cls,
        claims: List[GroundedClaim],
        evidence_map: Dict[str, EvidenceSpan],
    ) -> VerificationReport:
        """Audit a complete list of claims and generate a comprehensive VerificationReport."""
        results: List[VerificationResult] = []
        for claim in claims:
            res = cls.verify_claim(claim, evidence_map)
            if res.status == ClaimVerificationStatus.UNSUPPORTED and claim.evidence_ids:
                res = cls._recite(claim, evidence_map) or res
            results.append(res)
            # Update claim object with verification results
            claim.is_verified = res.is_supported
            claim.verification_status = res.status
            claim.verification_reason = res.reason
        return summarize_results(claims, results, evidence_map)


def summarize_results(
    claims: List[GroundedClaim],
    results: List[VerificationResult],
    evidence_map: Dict[str, EvidenceSpan],
) -> VerificationReport:
    """Count claim outcomes into a VerificationReport."""
    counts = {status: 0 for status in ClaimVerificationStatus}
    for res in results:
        counts[res.status] = counts.get(res.status, 0) + 1
    supported = counts[ClaimVerificationStatus.SUPPORTED]
    partially = counts[ClaimVerificationStatus.PARTIALLY_SUPPORTED]
    unsupported = counts[ClaimVerificationStatus.UNSUPPORTED]
    contradicted = counts[ClaimVerificationStatus.CONTRADICTED]
    insufficient = counts[ClaimVerificationStatus.INSUFFICIENT_EVIDENCE]

    total_citations_referenced = sum(len(c.evidence_ids) for c in claims)
    valid_citations_count = sum(1 for c in claims for eid in c.evidence_ids if eid in evidence_map)

    total = len(claims)
    support_rate = (supported / total) if total > 0 else 1.0
    unsupported_rate = (unsupported / total) if total > 0 else 0.0
    contra_rate = (contradicted / total) if total > 0 else 0.0
    citation_prec = (valid_citations_count / total_citations_referenced) if total_citations_referenced > 0 else 1.0

    # Citation recall: claims that cite at least 1 valid evidence / total claims
    claims_with_valid_citations = sum(
        1 for c in claims if any(eid in evidence_map for eid in c.evidence_ids)
    )
    citation_rec = (claims_with_valid_citations / total) if total > 0 else 1.0

    return VerificationReport(
        total_claims=total,
        supported_claims=supported,
        partially_supported_claims=partially,
        unsupported_claims=unsupported,
        contradicted_claims=contradicted,
        insufficient_evidence_claims=insufficient,
        claim_support_rate=support_rate,
        unsupported_claim_rate=unsupported_rate,
        contradiction_rate=contra_rate,
        citation_precision=citation_prec,
        citation_recall=citation_rec,
        is_fully_grounded=total > 0 and supported == total,
        results=results,
    )


def _dates_match(claim: Optional[GroundedClaim], res: VerificationResult, evidence_map: Dict[str, EvidenceSpan]) -> bool:
    """The claim states complete dates and every one of them is in the clauses it cites."""
    from src.temporal.dates import find_dates
    dates = {d for _, _, d in find_dates(claim.text if claim else "", short_years=True)}
    cited = " \n ".join(evidence_map[e].raw_text or "" for e in res.evidence_ids if e in evidence_map)
    return bool(dates) and dates <= {d for _, _, d in find_dates(cited, short_years=True)}


def apply_judge(
    claims: List[GroundedClaim],
    report: VerificationReport,
    verdicts: Dict[str, str],
    reasons: Dict[str, str],
    evidence_map: Dict[str, EvidenceSpan],
) -> VerificationReport:
    """Fold the meaning check (src/rag/judge.py) into the report. It can reject what the
    deterministic checks accepted. The other way round it can only soften: when they
    called a claim contradicted on wording alone and the meaning check read the clause
    and found the claim supported, the claim counts as partly supported. The answer is
    then shown as not fully verified instead of being hidden for one such line; it is
    never marked verified. Wrong numbers and dates stay rejected."""
    by_id = {c.claim_id: c for c in claims}
    new_results: List[VerificationResult] = []
    for res in report.results:
        verdict = verdicts.get(res.claim_id)
        accepted = res.status in (ClaimVerificationStatus.SUPPORTED, ClaimVerificationStatus.PARTIALLY_SUPPORTED)
        if accepted and verdict in ("not_supported", "contradicted"):
            status = (ClaimVerificationStatus.CONTRADICTED if verdict == "contradicted"
                      else ClaimVerificationStatus.UNSUPPORTED)
            why = reasons.get(res.claim_id) or "the cited clause does not say this"
            res = res.model_copy(update={
                "status": status, "is_supported": False, "resolved_citations": res.resolved_citations,
                "reason": f"Meaning check: {why}",
            })
            claim = by_id.get(res.claim_id)
            if claim is not None:
                claim.is_verified = False
                claim.verification_status = status
                claim.verification_reason = res.reason
        elif (res.status == ClaimVerificationStatus.CONTRADICTED and verdict == "supported"
                and ((res.reason or "").startswith(_WORDING_CHECKS) or (
                    # "A does not renew, B renews automatically": one sentence, two contracts
                    (res.reason or "").startswith("Contradiction:")
                    and len({evidence_map[e].document_id for e in res.evidence_ids if e in evidence_map}) > 1))):
            cited = [evidence_map[e] for e in res.evidence_ids if e in evidence_map]
            res = res.model_copy(update={"status": ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                                         "resolved_citations": res.resolved_citations or [_citation(sp) for sp in cited],
                                         "reason": f"{res.reason} The meaning check found it supported."})
            claim = by_id.get(res.claim_id)
            if claim is not None:
                claim.verification_status = res.status
                claim.verification_reason = res.reason
        elif (verdict == "supported" and (res.reason or "").startswith(("Partially supported:", "Unsupported: Only"))
                and _dates_match(by_id.get(res.claim_id), res, evidence_map)):
            # "May 3, 2006 is the date of this agreement": too short for the word count, but
            # its dates are in the cited clause and the meaning check read it there.
            res = res.model_copy(update={"status": ClaimVerificationStatus.SUPPORTED, "is_supported": True,
                                         "reason": "The dates match the cited clause and the meaning check found it supported."})
            claim = by_id[res.claim_id]
            claim.is_verified, claim.verification_status, claim.verification_reason = True, res.status, res.reason
        new_results.append(res)
    return summarize_results(claims, new_results, evidence_map)


REFUSAL_PHRASES = (
    "does not establish",
    "insufficient evidence",
    "no relevant contractual evidence",
    # "No non-compete provision appears in the sections of this contract that were searched."
    # Also worded "of this agreement" or "of these contracts": match what they share.
    "that were searched",
)


def decide_grounding_status(
    answer_text: str,
    report: VerificationReport,
    is_definition: bool = False,
    cited_text: Optional[str] = None,
) -> Tuple[ClaimVerificationStatus, bool]:
    """Single source of truth for the answer-level label.

    Rules:
    - Explicit refusal -> INSUFFICIENT_EVIDENCE.
    - No checkable claims: GENERAL_KNOWLEDGE for definitional questions, else
      UNSUPPORTED (never "supported" by default).
    - SUPPORTED only if every claim is supported by a cited span and, when `cited_text`
      is given, every quantity in the answer prose appears in the cited clauses.
    - Mixed -> PARTIALLY_SUPPORTED; any contradiction -> CONTRADICTED.
    """
    low = (answer_text or "").lower()
    if not low.strip():
        return ClaimVerificationStatus.INSUFFICIENT_EVIDENCE, True
    # A refusal is an answer that opens with one, or that has nothing checked to
    # offer. An answer that gives supported facts and then notes what the contract
    # does not say ("Section 17.1 ... does not establish a notice period for the
    # supplier") is judged on its claims.
    opening = re.split(r"(?<=[.!?])\s|\n", low.strip(), maxsplit=1)[0]
    # "An indemnity clause is ... (the contracts searched do not establish one)" explains the term.
    explains = is_definition and report.supported_claims == 0 and not any(p in opening for p in REFUSAL_PHRASES)
    if any(p in opening for p in REFUSAL_PHRASES) or (
            any(p in low for p in REFUSAL_PHRASES) and report.supported_claims == 0 and not explains):
        return ClaimVerificationStatus.INSUFFICIENT_EVIDENCE, True
    # A definition cites no clause, also when the model lists its sentences as claims.
    if report.total_claims == 0 or (explains and report.insufficient_evidence_claims == report.total_claims):
        if is_definition:
            return ClaimVerificationStatus.GENERAL_KNOWLEDGE, False
        return ClaimVerificationStatus.UNSUPPORTED, False
    if report.contradicted_claims > 0:
        return ClaimVerificationStatus.CONTRADICTED, False
    if report.supported_claims == report.total_claims:
        # The claims are what the model chose to list; the answer prose may say more.
        # A quantity in the prose that no cited clause contains is not supported.
        if cited_text is not None and _quantities(answer_text) - _quantities(cited_text):
            return ClaimVerificationStatus.PARTIALLY_SUPPORTED, False
        return ClaimVerificationStatus.SUPPORTED, False
    if report.supported_claims + report.partially_supported_claims > 0:
        return ClaimVerificationStatus.PARTIALLY_SUPPORTED, False
    if report.insufficient_evidence_claims == report.total_claims:
        return ClaimVerificationStatus.INSUFFICIENT_EVIDENCE, True
    return ClaimVerificationStatus.UNSUPPORTED, False
