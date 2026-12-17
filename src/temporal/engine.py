"""Deterministic Temporal Engine for ContractLens (Phase 8).

Parses contract temporal expressions, classifies them into explicit contractual timing
types, normalizes relative offsets, models recurrence without infinite instantiation,
and computes dates strictly when valid anchor dates are provided.
"""

import re
from datetime import date, datetime, timedelta
from typing import Optional, Dict, Any, Tuple
from dateutil.relativedelta import relativedelta

from src.temporal.dates import parse_contract_date

from src.models.obligation import (
    TemporalType,
    RecurrenceFrequency,
    RecurrenceRule,
    TemporalConstraint,
)


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}


def words_to_int(text: str) -> Optional[int]:
    """'one hundred twenty' -> 120, 'forty-five' -> 45, '30' -> 30; None if not a number."""
    t = text.strip().lower().replace("-", " ").replace(" and ", " ")
    if t.isdigit():
        return int(t)
    total, current, seen = 0, 0, False
    for w in t.split():
        if w in _UNITS:
            current += _UNITS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = max(current, 1) * 100
        elif w == "thousand":
            total += max(current, 1) * 1000
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


# "within thirty (30) days after", "no later than 2 business days before",
# "at least one hundred twenty (120) days prior to", "within two (2) years of"
_OFFSET = re.compile(
    r"\b(?:within|no later than|not later than|at least|not less than|no less than|no fewer than|prior to|by)\s+"
    r"(?:an?\s+)?(?:additional\s+)?"
    r"(?P<num>\d{1,4}|[a-z]+(?:[\s-]+(?:and\s+)?[a-z]+){0,4}?)"
    r"(?:\s*\((?P<paren>\d{1,4})\))?\s+"
    r"(?P<kind>calendar\s+|business\s+|working\s+)?"
    r"(?P<unit>days?|weeks?|months?|years?|hours?)\s+"
    r"(?P<rel>of|after|following|from|prior to|before|in advance of|preceding)\s+"
    r"(?P<anchor>[^,;.]+)",
    re.IGNORECASE,
)

# Frequency adverbs only: "within 12 months" is a deadline, not a monthly recurrence.
_RECURRENCE = re.compile(
    r"\b(bi-?weekly|semi-?annually|semi-?annual|annually|quarterly|monthly|weekly|daily)\b"
    r"|\b(?:each|every|per)\s+(calendar\s+)?(month|quarter|year|week|day)\b",
    re.IGNORECASE,
)


def _add_business_days(start: "date", days: int) -> "date":
    """Move `days` business days (Mon-Fri) from `start`; public holidays are not known."""
    step = 1 if days >= 0 else -1
    d, left = start, abs(days)
    while left:
        d += timedelta(days=step)
        if d.weekday() < 5:
            left -= 1
    return d


class TemporalEngine:
    """Deterministic contract temporal parser and normalizer."""

    @staticmethod
    def parse_temporal_expression(text: str) -> TemporalConstraint:
        """Parse natural contract language into a structured TemporalConstraint.

        Distinguishes:
        - FIXED_DATE: Concrete calendar date
        - RELATIVE_OFFSET: Standard offset (e.g. Net 30, within 30 days of receipt)
        - EVENT_RELATIVE: Triggered by breach, notice, termination, change of control
        - RECURRING: Periodic frequency (monthly, quarterly, annually)
        - CONDITIONAL: "If X occurs, party shall..."
        - ONGOING: Continuous requirement (maintain insurance, keep confidential)
        - UNSPECIFIED: No timing information
        """
        clean_text = text.strip()
        lower = clean_text.lower()

        # 1. Check for CONDITIONAL triggers
        cond_match = re.search(r"\b(?:if|in the event (?:that|of)|upon the occurrence of)\b\s+([^,;]+)[,;]\s*(.+)", clean_text, re.IGNORECASE)
        if cond_match and ("shall" in lower or "must" in lower or "agrees to" in lower or "within" in lower):
            cond_expr = cond_match.group(1).strip()
            remainder = cond_match.group(2).strip()
            sub_temporal = TemporalEngine.parse_temporal_expression(remainder)
            return TemporalConstraint(
                temporal_type=TemporalType.CONDITIONAL,
                raw_expression=clean_text,
                offset_days=sub_temporal.offset_days,
                offset_months=sub_temporal.offset_months,
                anchor_event=sub_temporal.anchor_event or f"condition_{cond_expr[:30].strip()}",
                condition=cond_expr,
                is_resolved=False
            )

        # 2. RECURRING obligations ("monthly report", "each quarter"). A deadline in
        #    the same sentence is kept: "monthly fee within 30 days of invoice".
        rec = _RECURRENCE.search(clean_text)
        if rec:
            word = (rec.group(1) or rec.group(3) or "").lower().replace("-", "")
            freq, interval = {
                "daily": (RecurrenceFrequency.DAILY, 1), "day": (RecurrenceFrequency.DAILY, 1),
                "weekly": (RecurrenceFrequency.WEEKLY, 1), "week": (RecurrenceFrequency.WEEKLY, 1),
                "biweekly": (RecurrenceFrequency.WEEKLY, 2),
                "monthly": (RecurrenceFrequency.MONTHLY, 1), "month": (RecurrenceFrequency.MONTHLY, 1),
                "quarterly": (RecurrenceFrequency.QUARTERLY, 1), "quarter": (RecurrenceFrequency.QUARTERLY, 1),
                "annually": (RecurrenceFrequency.ANNUAL, 1), "year": (RecurrenceFrequency.ANNUAL, 1),
                "semiannually": (RecurrenceFrequency.CUSTOM, 6), "semiannual": (RecurrenceFrequency.CUSTOM, 6),
            }.get(word, (RecurrenceFrequency.CUSTOM, 1))
            offset = TemporalEngine._parse_offset(clean_text)
            return TemporalConstraint(
                temporal_type=TemporalType.RECURRING,
                raw_expression=clean_text,
                recurrence=RecurrenceRule(frequency=freq, interval=interval, anchor_description=clean_text),
                **(offset or {}),
                is_resolved=False
            )

        # 3. Check for ONGOING covenants
        if any(phrase in lower for phrase in [
            "at all times", "throughout the term", "during the term", "maintain insurance",
            "keep in force", "maintain in effect", "shall maintain", "shall keep confidential",
            "at its own expense maintain", "continuing obligation"
        ]):
            return TemporalConstraint(
                temporal_type=TemporalType.ONGOING,
                raw_expression=clean_text,
                anchor_event="contract_term",
                is_resolved=False
            )

        # 4. FIXED_DATE (only when no relative deadline is stated)
        offset = TemporalEngine._parse_offset(clean_text)
        fixed = parse_contract_date(clean_text)
        if fixed and not offset:
            iso_date = fixed.isoformat()
            return TemporalConstraint(
                temporal_type=TemporalType.FIXED_DATE,
                raw_expression=clean_text,
                anchor_date=iso_date,
                calculated_date=iso_date,
                is_resolved=True
            )

        # 5. RELATIVE_OFFSET or EVENT_RELATIVE
        if offset:
            anchor_event = offset["anchor_event"]
            is_event_rel = any(k in anchor_event for k in ["breach", "discovery", "termination", "dispute", "audit", "change_of_control", "written_notice", "claim"])
            return TemporalConstraint(
                temporal_type=TemporalType.EVENT_RELATIVE if is_event_rel else TemporalType.RELATIVE_OFFSET,
                raw_expression=clean_text,
                **offset,
                is_resolved=False
            )

        # Net payment terms (e.g., "Net 30", "Net 45")
        net_match = re.search(r"\bnet\s+(\d{1,3})\b", lower)
        if net_match:
            days = int(net_match.group(1))
            return TemporalConstraint(
                temporal_type=TemporalType.RELATIVE_OFFSET,
                raw_expression=clean_text,
                offset_days=days,
                anchor_event="invoice_date",
                is_resolved=False
            )

        # Unspecified timing
        return TemporalConstraint(
            temporal_type=TemporalType.UNSPECIFIED,
            raw_expression=clean_text,
            is_resolved=False
        )

    @staticmethod
    def _parse_offset(text: str) -> Optional[Dict[str, Any]]:
        """Offset fields for the first "N units after/before <event>" phrase, or None."""
        m = _OFFSET.search(text)
        if not m:
            return None
        value = int(m.group("paren")) if m.group("paren") else words_to_int(m.group("num"))
        if value is None:
            return None
        unit = m.group("unit").lower().rstrip("s")
        kind = (m.group("kind") or "").strip().lower()
        rel = m.group("rel").lower()
        lead = text[max(0, m.start()):m.start() + 12].lower()
        before = rel in ("prior to", "before", "in advance of", "preceding") or lead.startswith("prior to")
        fields: Dict[str, Any] = {
            "offset_direction": "before" if before else "after",
            "anchor_event": TemporalEngine._classify_anchor_event(m.group("anchor").strip()),
        }
        if unit == "day":
            fields["offset_days"] = value
            fields["business_days"] = kind in ("business", "working")
        elif unit == "week":
            fields["offset_days"] = value * 7
        elif unit == "month":
            fields["offset_months"] = value
        elif unit == "year":
            fields["offset_months"] = value * 12
        else:  # hours: below the resolution of a date deadline
            return None
        return fields

    @staticmethod
    def _classify_anchor_event(anchor_raw: str) -> str:
        """Classify anchor phrase into a standardized anchor event identifier."""
        lower = anchor_raw.lower()
        if "invoice" in lower or "receipt" in lower or "billing" in lower:
            return "invoice_received"
        if "breach" in lower or "default" in lower:
            return "breach_discovered"
        if "effective date" in lower or "commencement" in lower:
            return "effective_date"
        if "expiration" in lower or "end of the term" in lower:
            return "expiration_date"
        if "notice" in lower:
            return "notice_received"
        if "termination" in lower:
            return "termination_notice"
        if "delivery" in lower or "shipment" in lower:
            return "delivery_date"
        if "audit" in lower:
            return "audit_requested"
        # Fallback slug
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", lower).strip("_")
        return slug[:40] if slug else "unspecified_event"

    @staticmethod
    def calculate_deadline(
        constraint: TemporalConstraint,
        anchor_date_str: Optional[str] = None
    ) -> TemporalConstraint:
        """Calculate concrete calendar deadline when a valid anchor date is supplied.

        If anchor_date is missing or unknown, deadline status remains unresolved.
        NEVER invents or hallucinates an anchor date.
        """
        # If already fixed date, nothing to calculate
        if constraint.temporal_type == TemporalType.FIXED_DATE and constraint.calculated_date:
            return constraint

        if not anchor_date_str:
            # Anchor is unknown: return as unresolved without fabricating a date
            return constraint.model_copy(update={"is_resolved": False, "calculated_date": None})

        anchor = parse_contract_date(anchor_date_str)
        if anchor is None:
            return constraint.model_copy(update={"is_resolved": False, "calculated_date": None})
        anchor_date_str = anchor.isoformat()

        sign = -1 if constraint.offset_direction == "before" else 1
        if constraint.offset_months is not None:
            # Calendar months: 12 months from 31 Jan 2020 is 31 Jan 2021, not 25 Jan.
            calc_dt = anchor + relativedelta(months=sign * constraint.offset_months)
        elif constraint.offset_days is not None and constraint.business_days:
            calc_dt = _add_business_days(anchor, sign * constraint.offset_days)
        elif constraint.offset_days is not None:
            calc_dt = anchor + relativedelta(days=sign * constraint.offset_days)
        else:
            # Cannot calculate without offset
            return constraint.model_copy(update={"anchor_date": anchor_date_str, "is_resolved": False})

        calc_str = calc_dt.strftime("%Y-%m-%d")
        return constraint.model_copy(update={
            "anchor_date": anchor_date_str,
            "calculated_date": calc_str,
            "is_resolved": True
        })
