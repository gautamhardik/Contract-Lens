"""The dates a contract gives for itself.

Contracts often carry several: the date in the opening sentence, a different day on which
the agreement or its term starts, and the days the parties signed. An answer that picks
one of them is wrong half the time, so they are collected here with what each one is, and
the answer names them all when they differ.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List

from src.temporal.dates import find_dates

_KIND = r"(?:agreement|contract|addendum|amendment|schedule|lease|license|statement\s+of\s+work|order)"
_OPENING = re.compile(r"\b(?:(?:made|entered\s+into|executed)(?:\s+and\s+(?:entered\s+into|executed|made))?(?:\s+(?:and\s+)?effective)?"
                      r"(?:\s+(?:as\s+of|on|this|as\s+at))?|effective\s+(?:as\s+of|on|as\s+at)|is\s+(?:dated|made|effective)(?:\s+as\s+of)?|dated(?:\s+as\s+of)?)"
                      r"\s*(?:,\s*)?(?:as\s+of\s+)?(?:the\s+|this\s+)?$", re.I)
# "to that certain Master Agreement dated as of ...": the date of another agreement.
_OTHER = re.compile(r"\b(?:that|a)\s+certain\b|\bto\s+that\b|\bpreviously\b|\bwhereas\b", re.I)
_LABEL = re.compile(r"\beffective\s+date(?:\s+of\s+(?:this\s+)?" + _KIND + r")?\s*(?:is\b|[:\-\u2013])?\s*$", re.I)
_START = re.compile(r"\b(?:this|the)\s+(?:[\w-]+\s+)?(?:agreement|contract|term|addendum|amendment|lease)\b[^.;]{0,80}?"
                    r"\b(?:commences?|commencing|begins?|beginning|starts?|come\s+into\s+(?:force|effect)|takes?\s+effect|becomes?\s+effective|be\s+effective)"
                    r"\s*(?:on|as\s+of|from)?\s*(?:the\s+)?$", re.I)
_SIGNED = re.compile(r"(?:^|[\s_/])(?:date[d]?|date\s+signed|signed\s+on)\s*:\s*_*\s*$|\bexecuted\s+this\s+" + _KIND + r"\s+(?:on|as\s+of)\s+(?:the\s+)?$", re.I)
_SIGNATURE_BLOCK = re.compile(r"\bby\s*:|\bname\s*:|\btitle\s*:|/s/|\bin\s+witness\b|\bexecuted\s+this\b", re.I)

LABELS = {"opening": "date in the opening of the agreement", "effective": "date labelled as the effective date",
          "start": "date on which the agreement or its term starts", "signed": "date next to a signature"}


@dataclass
class AgreementDate:
    kind: str
    iso: str
    text: str
    excerpt: str
    block: Any


def agreement_dates(blocks: List[Any]) -> List[AgreementDate]:
    """The contract's own dates, at most one per kind and day; [] when none is found."""
    out: List[AgreementDate] = []
    read = 0  # characters of the document before this block
    prev = ""  # the end of the text before it: names and dates of a signature are often separate blocks

    def add(kind, b, t, s, e, iso):
        if any(d.kind == kind and (d.iso == iso or kind != "signed") for d in out):
            return
        a, z = max(0, s - 220), min(len(t), e + 160)
        lead = f"\u2026 {prev[-220:].strip()}\n" if kind == "signed" and not a and prev else "\u2026 " if a else ""
        out.append(AgreementDate(kind, iso, " ".join(t[s:e].split()), lead + t[a:z].strip() + (" \u2026" if z < len(t) else ""), b))

    for b in blocks:
        t = b.normalized_text or b.raw_text or ""
        for s, e, iso in find_dates(t, short_years=True):
            before = t[max(0, s - 160):s]
            slash = t[s:e].count("/") == 2
            if _SIGNED.search(before) and _SIGNATURE_BLOCK.search((prev + "\n" + t[:e + 300])[-(e + 300 - max(0, s - 400)):] if s < 400 else t[s - 400:e + 300]):
                add("signed", b, t, s, e, iso)
            elif slash and len(t[s:e]) < 9:
                continue  # 3/4/11 counts only on a signature line
            elif _START.search(before):
                add("start", b, t, s, e, iso)
            elif _LABEL.search(before) and read + s < 6000:
                add("effective", b, t, s, e, iso)
            elif read + s < 1500 and _OPENING.search(before) and not _OTHER.search(t[max(0, s - 240):s]):
                add("opening", b, t, s, e, iso)
        read += len(t)
        prev = (prev + "\n" + t)[-400:]
    return out


# "When was this signed?", "the effective date", "when does it take effect?"
_ASKS = re.compile(
    r"\beffective\s+date\b|\b(?:agreement|contract)\s+date\b|\bdate\s+(?:of|on)\s+(?:this|the|that|its?)\b(?!\s+(?:notice|invoice|payment|delivery|terminat|expir|renew))"
    r"|\b(?:when|what\s+(?:day|date)|which\s+(?:day|date))\b[^?]{0,90}\b(?:signed|executed|made|entered\s+into|dated|take\s+effect|takes\s+effect|took\s+effect|"
    r"(?:come|came|go|goes|comes)\s+into\s+(?:force|effect)|become\s+effective|effective|start|begin|commence)s?\b", re.I)


def asks_for_agreement_date(query: str) -> bool:
    return bool(_ASKS.search(query or "")) and not re.search(r"\b(?:notice|payment|invoice|warranty|renewal)\b", query, re.I)


def differing_dates(blocks: List[Any]) -> List[AgreementDate]:
    """The dates to name in the answer when the contract gives more than one, else []."""
    found = agreement_dates(blocks)
    keep: List[AgreementDate] = []
    for d in found:
        if d.kind != "signed" or d.iso not in {k.iso for k in keep}:
            keep.append(d)
    order = {"opening": 0, "effective": 1, "start": 2, "signed": 3}
    keep.sort(key=lambda d: order[d.kind])
    return keep[:5] if len({d.iso for d in keep}) > 1 else []
