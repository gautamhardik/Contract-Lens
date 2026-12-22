"""How contracts word the things people ask about.

People ask "is liability capped?"; the clause says "in no event shall ... exceed the
fees paid". When a first search finds no answer, the question is searched again with
these terms (src/agent/executor.py) before the app says something is not there.
General drafting vocabulary only: nothing here comes from a particular contract.
"""
from __future__ import annotations

import re
from typing import List, Tuple

_TERMS: List[Tuple[str, str]] = [
    (r"\bwho (?:are|is|were) the\b[^?]*\bpart|\bparties to\b|\bwho (?:signed|entered|executed)\b|\bcounterpart(?:y|ies)\b",
     "made and entered into by and between corporation company hereinafter referred to as whose address"),
    (r"\bgovern\w*\b|\bchoice of law\b|\bjurisdiction\b|\bwhich law\b",
     "governed by construed in accordance with laws of the State jurisdiction courts miscellaneous"),
    (r"\bdate of (?:this|the)\b|\bdated\b|\bsigned\b|\btake[sn]? effect\b|\beffective\b|\bcommence|\bstart date\b",
     "made and entered into as of dated effective date commencement day of between by and among"),
    (r"\bexpir\w*|\bhow long\b|\binitial term\b|\bduration\b|\bend date\b",
     "term of this agreement shall commence continue in force until expire initial term years unless terminated"),
    (r"\brenew\w*|\bextend|\bextension", "renew automatically successive additional periods extension term notice of non-renewal"),
    (r"\bterminat\w*|\bcancel\w*|\bwithout cause\b|\bconvenience\b",
     "terminate at any time without cause for convenience upon days prior written notice for any reason"),
    (r"\bassign\w*|\btransfer\w*", "assign transfer delegate prior written consent successors and permitted assigns binding upon change of control"),
    (r"\bliab\w*|\bcap(?:ped)?\b|\bdamages\b",
     "in no event shall liable aggregate liability exceed amount paid limitation of liability consequential indirect damages"),
    (r"\bcompet\w*|\bnon-?compete\b|\brestrict\w*",
     "shall not directly or indirectly engage compete competing business competitor during the term restrictive covenant"),
    (r"\bexclusiv\w*", "exclusive exclusivity sole and exclusive right shall not appoint any other solely"),
    (r"\baudit\w*|\binspect\w*|\bbooks\b|\brecords\b",
     "audit inspect examine books and records access to records upon reasonable notice accountant auditor"),
    (r"\binsur\w*", "insurance maintain coverage commercial general liability policy per occurrence certificate additional insured"),
    (r"\bminimum\b|\bcommitment\b|\bvolume\b",
     "minimum purchase quantity not less than at least guaranteed annual minimum royalty shall purchase shortfall"),
    (r"\bwarrant\w*", "warrants warranty period months from delivery defects materials workmanship shelf life"),
    (r"\bconfiden\w*|\bnda\b|\bnon-?disclosure\b", "confidential information shall not disclose hold in confidence survive years after termination"),
    (r"\bindemn\w*", "indemnify defend hold harmless from and against claims losses"),
    (r"\bpay\w*|\binvoice\w*|\bfees?\b|\bprice\b", "payment due within days of receipt of invoice fees payable late interest net"),
    (r"\bintellectual property\b|\bip\b|\bowns?\b|\bownership\b|\blicen[sc]e\w*",
     "intellectual property ownership right title and interest work product license grant patents copyrights"),
    (r"\bdispute\w*|\barbitrat\w*", "dispute arbitration mediation rules venue binding settle negotiate"),
    (r"\bcure\b|\bbreach\w*|\bdefault\w*", "material breach fails to cure within days after written notice default remedy"),
    (r"\bforce majeure\b", "force majeure beyond reasonable control acts of God delay"),
]


def second_search_query(question: str) -> str:
    """The question plus the wording contracts use for its subject ("" when unknown)."""
    low = (question or "").lower()
    extra = [terms for pattern, terms in _TERMS if re.search(pattern, low)]
    return " ".join(extra[:3])
