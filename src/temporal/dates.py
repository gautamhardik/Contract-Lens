"""Parse the date phrases contracts use into real dates.

Extracted dates used to be kept as raw strings ("June 1, 2005") and then compared as
strings, which orders "October 6, 2005" after "June 1, 2015".
"""
from __future__ import annotations

import re
from datetime import date
from typing import List, Optional, Tuple

from dateutil import parser as _dateparser

_MONTHS = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
           r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
# Scanned and filed copies split ordinals: "16t h day of May".
_ORD = r"(?:s\s?t|n\s?d|r\s?d|t\s?h)"
# Only complete dates (day, month and year) count; "June 2005" or "Section 12.4 of 2003" do not.
_PATTERNS = [
    # the 5th day of March, 2020
    (re.compile(rf"(\d{{1,2}})\s?{_ORD}?\s+day\s+of\s+({_MONTHS}),?\s+(\d{{4}})", re.I), "dmy"),
    # March 5, 2020 / March 5th 2020
    (re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}}){_ORD}?,?\s+(\d{{4}})\b", re.I), "mdy"),
    # 5 March 2020
    (re.compile(rf"\b(\d{{1,2}}){_ORD}?\s+({_MONTHS}),?\s+(\d{{4}})\b", re.I), "dmy"),
    # 2020-03-05
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "iso"),
    # 03/05/2020 (US order, as in US filings)
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "us"),
]


_ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
             "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth twenty-first "
             "twenty-second twenty-third twenty-fourth twenty-fifth twenty-sixth twenty-seventh "
             "twenty-eighth twenty-ninth thirtieth thirty-first").split()
# "the first day of June, 2006"
_WORD_DAY = re.compile(r"\b(" + "|".join(sorted((o.replace("-", r"[\s-]") for o in _ORDINALS), key=len, reverse=True))
                       + rf")\s+day\s+of\s+({_MONTHS}),?\s+(\d{{4}})\b", re.I)


def _word_dates(text: str) -> List[Tuple[int, int, date]]:
    out = []
    for m in _WORD_DAY.finditer(text):
        day = _ORDINALS.index(re.sub(r"\s+", "-", m.group(1).lower())) + 1
        try:
            out.append((m.start(), m.end(), date(int(m.group(3)), _month_number(m.group(2)), day)))
        except ValueError:
            continue
    return out


def _month_number(name: str) -> int:
    return _dateparser.parse(f"{name.rstrip('.')} 1 2000").month


def parse_contract_date(text: Optional[str]) -> Optional[date]:
    """Return the first complete date in `text`, or None.

    Accepts "June 1, 2005", "1 June 2005", "2005-06-01", "06/01/2005" (US order) and
    "the 1st day of June, 2005". Partial dates are not completed with guessed parts.
    """
    if not text:
        return None
    t = " ".join(str(text).split())
    best = None
    for rx, kind in _PATTERNS:
        m = rx.search(t)
        if not m or (best is not None and m.start() >= best[0]):
            continue
        try:
            if kind == "dmy":
                d = date(int(m.group(3)), _month_number(m.group(2)), int(m.group(1)))
            elif kind == "mdy":
                d = date(int(m.group(3)), _month_number(m.group(1)), int(m.group(2)))
            elif kind == "iso":
                d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            else:
                d = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except (ValueError, OverflowError):
            continue  # e.g. February 30
        best = (m.start(), d)
    for start, _, d in _word_dates(t)[:1]:
        if best is None or start < best[0]:
            best = (start, d)
    return best[1] if best else None


# 3/4/11: only read where a date is expected (signature lines), never in running text.
_SHORT_YEAR = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{2})(?![\d/])")


def find_dates(text: Optional[str], short_years: bool = False) -> List[Tuple[int, int, str]]:
    """Every complete date in `text` as (start, end, ISO date), in order of position."""
    if not text:
        return []
    found = {}
    for rx, kind in _PATTERNS:
        for m in rx.finditer(text):
            if any(s <= m.start() < e for s, e in found):
                continue  # inside a date already found by an earlier pattern
            try:
                if kind == "dmy":
                    d = date(int(m.group(3)), _month_number(m.group(2)), int(m.group(1)))
                elif kind == "mdy":
                    d = date(int(m.group(3)), _month_number(m.group(1)), int(m.group(2)))
                elif kind == "iso":
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                else:
                    d = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            except (ValueError, OverflowError):
                continue
            found[(m.start(), m.end())] = d.isoformat()
    for s, e, d in _word_dates(text):
        found[(s, e)] = d.isoformat()
    for m in _SHORT_YEAR.finditer(text) if short_years else ():
        yy = int(m.group(3))
        try:
            found[(m.start(), m.end())] = date(yy + (2000 if yy < 69 else 1900), int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            continue
    return sorted((s, e, iso) for (s, e), iso in found.items())


def iso_or_none(text: Optional[str]) -> Optional[str]:
    d = parse_contract_date(text)
    return d.isoformat() if d else None
