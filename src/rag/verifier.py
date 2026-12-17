"""Deterministic Claim and Evidence Verification Engine for ContractLens (Phase 16).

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
               "inc", "llc", "corp", "corporation", "ltd", "limited", "party", "parties", "also", "only", "then"}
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
    low = (text or "").lower()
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

    @classmethod
    def verify_claim(
        cls,
        claim: GroundedClaim,
        evidence_map: Dict[str, EvidenceSpan],
    ) -> VerificationResult:
        """Independently verify whether cited evidence supports a specific claim."""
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
        claim_numbers = set(re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?\b", claim_text))
        # If claim asserts specific numbers (like '60' or '30' or '2,000,000'), they must appear in evidence
        if claim_numbers:
            evidence_numbers = set(re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?\b", combined_source_text))
            unsupported_numbers = claim_numbers - evidence_numbers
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
        ev_has_may = bool(re.search(r"\bmay\b", combined_norm_text))

        if claim_has_may and not ev_has_may and ev_has_shall:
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
        claim_parts = _split_clause(claim_text)
        if claim_parts:
            c_subj, c_neg, c_pred = claim_parts
            c_actors, c_pred_stems = _actors(c_subj, claim_text + " " + combined_source_text), _stems(c_pred)
            best = None
            for sp in spans:
                for sent in _sentences(sp.raw_text or sp.normalized_text or ""):
                    parts = _split_clause(sent)
                    if not parts or not c_pred_stems:
                        continue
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
                if c_neg != e_neg:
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
            EvidenceCitation(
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
    def verify_all_claims(
        cls,
        claims: List[GroundedClaim],
        evidence_map: Dict[str, EvidenceSpan],
    ) -> VerificationReport:
        """Audit a complete list of claims and generate a comprehensive VerificationReport."""
        results: List[VerificationResult] = []
        supported = 0
        partially = 0
        unsupported = 0
        contradicted = 0
        insufficient = 0

        valid_citations_count = 0
        total_citations_referenced = 0

        for claim in claims:
            res = cls.verify_claim(claim, evidence_map)
            results.append(res)

            # Update claim object with verification results
            claim.is_verified = res.is_supported
            claim.verification_status = res.status
            claim.verification_reason = res.reason

            if res.status == ClaimVerificationStatus.SUPPORTED:
                supported += 1
            elif res.status == ClaimVerificationStatus.PARTIALLY_SUPPORTED:
                partially += 1
            elif res.status == ClaimVerificationStatus.UNSUPPORTED:
                unsupported += 1
            elif res.status == ClaimVerificationStatus.CONTRADICTED:
                contradicted += 1
            elif res.status == ClaimVerificationStatus.INSUFFICIENT_EVIDENCE:
                insufficient += 1

            for eid in claim.evidence_ids:
                total_citations_referenced += 1
                if eid in evidence_map:
                    valid_citations_count += 1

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

        is_fully_grounded = total > 0 and supported == total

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
            is_fully_grounded=is_fully_grounded,
            results=results,
        )


REFUSAL_PHRASES = (
    "does not establish",
    "insufficient evidence",
    "no relevant contractual evidence",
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
    if not low.strip() or any(p in low for p in REFUSAL_PHRASES):
        return ClaimVerificationStatus.INSUFFICIENT_EVIDENCE, True
    if report.total_claims == 0:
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
