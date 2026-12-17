"""Operational Risk and Review Signal Engine for ContractLens (Phases 25 & 26).

Answers the executive question: "What should I worry about across these contracts?"
Rule-based signals implemented below (precision and recall have not been measured):
1. AUTO_RENEWAL_TRAP: Evergreen clauses or short opt-out windows.
2. AGGRESSIVE_PAYMENT_PENALTY: late interest >= 1.5%/month (18%/year) or payment window < 30 days.
3. SHORT_CURE_PERIOD: Cure periods under 15 days for operational breaches.
4. ASYMMETRIC_TERMINATION: only one named party may terminate for convenience.
Uncapped liability and amendment version drift are not implemented.
"""

import re
from typing import List, Dict, Any, Optional
from enum import Enum
from pydantic import BaseModel, Field

from src.models.canonical import CanonicalDocument, EvidenceReference
from src.models.intelligence import ContractIntelligence
from src.models.obligation import ContractObligation


class RiskSeverity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class RiskSignal(BaseModel):
    signal_id: str
    document_id: str
    filename: str
    risk_type: str
    severity: RiskSeverity
    title: str
    description: str
    clause_reference: Optional[str] = None
    recommendation: str
    evidence: Optional[EvidenceReference] = None


class ContractRiskReport(BaseModel):
    document_id: str
    filename: str
    total_signals: int
    risk_score: float  # 0 to 100
    signals: List[RiskSignal] = Field(default_factory=list)


def _sentences(text: str) -> List[str]:
    return [x for x in re.split(r"(?<=[.;])\s+", text or "") if x.strip()]


_PERIOD = re.compile(r"\b(\d{1,3}|[a-z]+(?:[\s-][a-z]+){0,3}?)\s*(?:\((\d{1,3})\))?\s*(?:calendar\s+|business\s+)?days?\b", re.I)


def _day_periods(text: str) -> List[int]:
    """Every "N days" period in the text, with number words ("ten (10) days") parsed."""
    from src.temporal.engine import words_to_int
    out = []
    for m in _PERIOD.finditer(text or ""):
        if m.group(2):
            n = int(m.group(2))
        else:
            # "within twenty one days": try the longest trailing run of words that is a number
            words = re.split(r"[\s-]+", m.group(1).lower())
            n = next((v for i in range(len(words)) if (v := words_to_int(" ".join(words[i:]))) is not None), None)
        if n:
            out.append(n)
    return out


def _monthly_rate(text: str) -> Optional[float]:
    """Interest rate in percent per month stated in the text, if any."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:percent\s*)?(per\s+month|a\s+month|monthly|per\s+annum|per\s+year|annually|a\s+year)?", text)
    if not m:
        return None
    rate = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if any(w in unit for w in ("annum", "year", "annually")):
        return rate / 12.0
    if unit:
        return rate
    return None  # a percentage with no period is not an interest rate we can compare


def _block_text(blocks, evidence) -> Optional[str]:
    bid = getattr(evidence, "block_id", None)
    for b in blocks:
        if bid and b.block_id == bid:
            return b.normalized_text
    return None


class RiskDetector:
    """Deterministic contractual risk detection engine."""

    @classmethod
    def analyze_contract(
        cls,
        doc: CanonicalDocument,
        intel: Optional[ContractIntelligence],
        obligations: Optional[List[ContractObligation]] = None,
    ) -> ContractRiskReport:
        """Scan a contract for non-standard, aggressive, or ambiguous risk signals."""
        signals: List[RiskSignal] = []
        did = doc.document_id
        fname = doc.filename
        sig_counter = 1

        blocks = doc.get_all_blocks(include_noise=False)

        def add(risk_type, severity, title, description, clause_reference, recommendation, evidence):
            nonlocal sig_counter
            signals.append(RiskSignal(
                signal_id=f"risk_{did}_{sig_counter:03d}", document_id=did, filename=fname,
                risk_type=risk_type, severity=severity, title=title, description=description,
                clause_reference=clause_reference, recommendation=recommendation, evidence=evidence,
            ))
            sig_counter += 1

        # 1. Auto-renewal. A long non-renewal notice window is easy to miss.
        if intel and intel.renewal_language.is_found:
            raw_ren = intel.renewal_language.raw_value or ""
            ren_text = f"{raw_ren} {_block_text(blocks, intel.renewal_language.evidence) or ''}"
            if re.search(r"automatic|successive|renew", ren_text, re.I):
                notice = max(_day_periods(ren_text), default=None)
                severity = RiskSeverity.HIGH if notice and notice >= 60 else RiskSeverity.MEDIUM
                window = f" Non-renewal notice: {notice} days." if notice else ""
                add("AUTO_RENEWAL_TRAP", severity, "Automatic Renewal Mechanism",
                    f"Contract contains automatic extension language: '{raw_ren}'.{window}",
                    "Term and Renewal Clause",
                    "Set a reminder before the non-renewal notice deadline to avoid unintended renewal.",
                    intel.renewal_language.evidence)

        # 2. Short payment window (under 30 days, or due on receipt).
        if intel and intel.payment_terms.is_found and intel.payment_terms.normalized_value:
            val = intel.payment_terms.normalized_value
            days = getattr(val, "payment_days", None)
            raw_pt = (getattr(val, "raw_text", "") or "").lower()
            if (days is not None and days < 30) or re.search(r"\bimmediate|upon receipt|on receipt", raw_pt):
                label = f"Net {days}" if days is not None else raw_pt
                add("AGGRESSIVE_PAYMENT_PENALTY", RiskSeverity.HIGH, "Short Payment Window",
                    f"Payment terms require fast turnaround ({label}), risking default on invoice disputes.",
                    "Payment Clause", "Negotiate standard commercial Net 30 or Net 60 days.",
                    intel.payment_terms.evidence)

        # 3. Late-payment interest of at least 1.5 % per month (18 % per year).
        for b in blocks:
            for sent in _sentences(b.normalized_text):
                low = sent.lower()
                if not re.search(r"\blate\b|past[\s-]due|overdue|\bdelinquent", low):
                    continue
                rate = _monthly_rate(low)
                if rate is not None and rate >= 1.5:
                    add("AGGRESSIVE_PAYMENT_PENALTY", RiskSeverity.MEDIUM, "Late Payment Interest Surcharge",
                        f"Late payments accrue interest of about {rate:.2f}% per month: '{sent.strip()[:240]}'.",
                        b.section_title or "Payment Clause",
                        "Confirm the finance team's payment schedule avoids late charges.",
                        b.to_evidence_ref(fname))
                    break
            else:
                continue
            break

        # 4. Short cure period (under 15 days).
        for b in blocks:
            hit = None
            for sent in _sentences(b.normalized_text):
                if re.search(r"\bcure[sd]?\b", sent, re.I):
                    short = [d for d in _day_periods(sent) if d < 15]
                    if short:
                        hit = (sent, min(short))
                        break
            if hit:
                add("SHORT_CURE_PERIOD", RiskSeverity.HIGH, "Accelerated Default Cure Period",
                    f"Breach cure window is unusually short ({hit[1]} days): '{hit[0].strip()[:240]}'.",
                    b.section_title or "Default and Cure Clause",
                    "Request a standard 30-day cure period for non-monetary breaches.",
                    b.to_evidence_ref(fname))
                break

        # 5. Asymmetric termination for convenience: only one named side may exit at will.
        holders, holder_ev = set(), None
        mutual = False
        for b in blocks:
            for sent in _sentences(b.normalized_text):
                if not re.search(r"for\s+(?:its\s+)?convenience|without\s+cause", sent, re.I):
                    continue
                m = re.search(r"([A-Za-z][\w\s,.&'-]{0,60}?)\s+(?:may|shall\s+have\s+the\s+right\s+to|has\s+the\s+right\s+to)\s+(?:at\s+any\s+time\s+)?terminate", sent, re.I)
                if not m:
                    continue
                subject = m.group(1).strip().split(",")[-1].strip().lower()
                if re.search(r"\b(either|each|both|any)\s+part(y|ies)\b", subject):
                    mutual = True
                else:
                    holders.add(re.sub(r"^(?:the|then|and|or)\s+", "", subject)[-40:])
                    holder_ev = holder_ev or (b, sent)
        if holders and not mutual and len(holders) == 1:
            b, sent = holder_ev
            add("ASYMMETRIC_TERMINATION", RiskSeverity.MEDIUM, "One-Sided Termination for Convenience",
                f"Only one party ('{next(iter(holders))}') may terminate for convenience: '{sent.strip()[:240]}'.",
                b.section_title or "Termination Clause",
                "Plan a transition runway, or negotiate a mutual convenience right or exit fee.",
                b.to_evidence_ref(fname))

        # Calculate risk score (0 to 100)
        score_weights = {
            RiskSeverity.LOW: 10,
            RiskSeverity.MEDIUM: 25,
            RiskSeverity.HIGH: 45,
            RiskSeverity.CRITICAL: 70,
        }
        total_weight = sum(score_weights[s.severity] for s in signals)
        risk_score = min(100.0, float(total_weight))

        return ContractRiskReport(
            document_id=did,
            filename=fname,
            total_signals=len(signals),
            risk_score=risk_score,
            signals=signals,
        )

    @classmethod
    def scan_portfolio(
        cls,
        canonical_docs: List[CanonicalDocument],
        intelligence_docs: Dict[str, ContractIntelligence],
        obligations_by_doc: Optional[Dict[str, List[ContractObligation]]] = None,
    ) -> List[ContractRiskReport]:
        """Run risk scan across all contracts in the portfolio."""
        reports: List[ContractRiskReport] = []
        for doc in canonical_docs:
            did = doc.document_id
            intel = intelligence_docs.get(did)
            obs = obligations_by_doc.get(did, []) if obligations_by_doc else []
            rep = cls.analyze_contract(doc, intel, obs)
            reports.append(rep)
        return sorted(reports, key=lambda r: r.risk_score, reverse=True)
