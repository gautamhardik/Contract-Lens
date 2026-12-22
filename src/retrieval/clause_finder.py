"""Find the clause for each item a question lists ("a table of the term, renewal and assignment").

One search for a question that names eight things ranks passages by all of them together:
a clause about one item can lose its place to passages that touch several, and the answer
then says "not stated" about a term the contract states. Here every item is looked up on
its own in the full text of each contract, by the wording such clauses use.

A find is a candidate, not a fact: "assign" also appears in recitals. The model reads
the text and decides. General drafting vocabulary only: nothing comes from one contract.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, List, Tuple


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    asked: "re.Pattern[str]"
    cues: Tuple[Tuple["re.Pattern[str]", float], ...]


@dataclass
class Find:
    item: Item
    block: Any
    start: int
    excerpt: str
    score: float


def _item(key: str, label: str, asked: str, *cues: Tuple[str, float]) -> Item:
    return Item(key, label, re.compile(asked, re.I), tuple((re.compile(p, re.I), w) for p, w in cues))


# What a cue is worth: 3 = this wording is the clause, 2 = usual in it, 1 = supports it.
ITEMS: List[Item] = [
    _item("parties", "parties", r"\bpart(?:y|ies)\b",
          (r"\bby\s+and\s+(?:between|among)\b|\b(?:is|was)\s+(?:made|entered\s+into)\b.{0,80}\b(?:between|among)\b", 3),
          (r"\bentered\s+into\b|\bmade\s+(?:as\s+of|on|this)\b", 1), (r"\bhereinafter\b|\(\s*(?:the\s+)?[\"\u201c]", 1),
          (r"\bparty\s+a\s*:|\bbetween\s*:", 2)),
    _item("date", "agreement date", r"\b(?:agreement|effective|signing|contract|execution|start)\s+dates?\b|\bdate\s+of\s+(?:the|this)\s+(?:agreement|contract)\b|\bdated\b",
          (r"\b(?:made|entered\s+into|effective|dated)\b[^.;]{0,60}\b(?:as\s+of|this|on)\b[^.;]{0,40}\b(?:19|20)\d\d\b", 3),
          (r"\beffective\s+date\b", 1), (r"\bdate\s*:\s*\S", 1)),
    _item("term", "term and expiry", r"\bterm\b(?!\s+(?:sheet|loan))|\bduration\b|\bexpir\w*|\bend\s+date\b|\bhow\s+long\b",
          (r"\b(?:initial\s+)?term\s+of\s+(?:this|the)\s+(?:\w+\s+)?(?:agreement|contract|lease|license|addendum)\b.{0,60}\b(?:shall|will|is|commence|begin|runs?)", 3),
          (r"\b(?:agreement|contract|lease|license)\s+(?:shall|will|is|has)\b[^.;]{0,80}\b(?:terminate|expire|continue|remain|effective|in\s+effect)\b", 2.5),
          (r"[\"\u201c](?:initial\s+)?(?:term|contract\s+period)[\"\u201d]\s*(?:means|shall\s+mean|:)", 3),
          (r"[\"\u201c](?:initial\s+)?(?:term|contract\s+period|period)[\"\u201d,]", 2),
          (r"\b(?:shall|will)\s+(?:commence|begin|remain|continue|be|run|expire|terminate|end)\b[^.;]{0,120}\b(?:years?|months?|days|until|through|(?:19|20)\d\d|in\s+(?:full\s+)?(?:force|effect))", 2),
          (r"\bfor\s+(?:a|an)\s+(?:initial\s+)?(?:period|term)\s+of\b|\b(?:commencing|beginning)\b[^.;]{0,100}\b(?:ending|end|until|through|concluding|expiring)\b", 2),
          (r"\bexpir(?:e|es|ation)\b", 1), (r"\bterm\b", 1), (r"\b(?:years?|months?)\b", 1), (r"(?:^|\n)[^a-z\n]{0,14}(?:term|duration)\b[^\n]{0,30}(?:[.:\n]|$)", 2)),
    _item("renewal", "renewal", r"\brenew\w*|\bextension\b|\bextend\w*",
          (r"\b(?:automatic\w*|successive|additional)\b[^.;]{0,80}\b(?:renew\w*|extend\w*|extension|terms?|periods?)\b", 2),
          (r"\bagreement\b[^.;]{0,80}\b(?:renew\w*|extend\w*)", 2), (r"\brenew(?:al|ed|s|able)?\b", 2),
          (r"\bterm\b[^.;]{0,80}\bextend\w*|\bextend\w*[^.;]{0,60}\bterm\b", 2), (r"\bextend(?:ed|s)?\b[^.;]{0,80}\b(?:period|years?|agreement|contract)\b", 2), (r"\bnotice\b", 1), (r"\b(?:years?|months?)\b", 1)),
    _item("law", "governing law", r"\bgoverning\s+laws?\b|\bchoice\s+of\s+law\b|\bjurisdiction\b|\bgoverned\s+by\b|\bapplicable\s+law\b",
          (r"\b(?:governed|construed|interpreted|enforced)\b[^.;]{0,140}\blaws?\b", 3),
          (r"\blaws?\b[^.;]{0,100}\b(?:govern|apply|control)\b|\b(?:in\s+accordance\s+with|under|pursuant\s+to|subject\s+to)\s+(?:and\s+in\s+accordance\s+with\s+)?the\s+(?:internal\s+|substantive\s+)?laws?\s+of\b", 3),
          (r"\blegislation\b[^.;]{0,80}\bappl\w+|\bcompetent\s+court\b|\bcourts?\b[^.;]{0,60}\bjurisdiction\b", 2),
          (r"\blaws?\s+of\s+(?:the\s+)?(?:state|commonwealth|province|country|people|republic|united|england|[A-Z])", 1),
          (r"\bgoverning\s+law\b|\bapplicable\s+law\b", 2), (r"\bcourts?\b|\bjurisdiction\b", 1)),
    _item("assignment", "assignment", r"\bassign\w*|\btransfer(?:ab\w+|\s+of\s+(?:the|this)\s+(?:agreement|contract))\b",
          (r"\b(?:not|neither|no|nor|may|without)\b[^.;]{0,160}\b(?:assign(?:ed|able)?|transfer(?:red|able)?|delegate)\b", 2),
          (r"\b(?:assign\w*|transfer\w*)\b[^.;]{0,200}\bconsent\b|\bconsent\b[^.;]{0,120}\bassign\w*", 3),
          (r"\bagreement\b[^.;]{0,100}\bassign\w*|\bassign\w*[^.;]{0,60}\bagreement\b", 2),
          (r"\bsuccessors\b[^.;]{0,40}\bassigns\b", 1), (r"(?:^|\n|\.\s)[^a-z\n]{0,14}assign(?:ment|ability)\b", 1)),
    _item("convenience", "termination without cause", r"\bterminat\w*[^,;?]{0,30}\b(?:without\s+cause|for\s+convenience|at\s+will)\b|\bwithout\s+cause\b|\bfor\s+convenience\b",
          (r"\bterminat\w*[^.;]{0,160}\b(?:without\s+cause|for\s+(?:its\s+)?convenience|for\s+any\s+(?:reason|or\s+no)|at\s+any\s+time|at\s+will|with\s+or\s+without)\b", 3),
          (r"\b(?:at\s+any\s+time|without\s+cause|for\s+any\s+reason)\b[^.;]{0,120}\bterminat\w*", 3),
          (r"\bterminat\w*[^.;]{0,140}\b(?:days?|months?)\b[^.;]{0,40}\bnotice\b|\bnotice\b[^.;]{0,80}\bterminat\w*", 2.5),
          (r"\b(?:either|any|each)\s+party\b[^.;]{0,80}\b(?:terminat\w*|cancel\w*)|\b(?:terminat\w*|cancel\w*)\b[^.;]{0,30}\bby\s+(?:either|any|each)\s+party\b", 1),
          (r"\bterminable\b|\bmay\s+(?:also\s+)?(?:be\s+)?(?:terminated?|cancel\w*)\b", 1), (r"\bbreach|\bdefault|\binsolven|\bbankrupt", -1)),
    _item("termination", "termination", r"\bterminat\w*|\bcancel\w*",
          (r"\b(?:may|right\s+to|entitled\s+to|shall)\b[^.;]{0,60}\bterminate\b", 3), (r"\bbreach|\bdefault|\bcure\b|\binsolven|\bbankrupt", 1),
          (r"\bnotice\b", 1), (r"\bterminat\w*", 1)),
    _item("liability", "liability cap", r"\bliabilit\w*|\bcap(?:ped)?\b|\bdamages\b",
          (r"\bliab\w+\b[^.;]{0,200}\b(?:exceed|limited\s+to|in\s+excess\s+of|greater\s+than|maximum|more\s+than)\b", 3),
          (r"\bin\s+no\s+event\b[^.;]{0,200}\bliab\w*|\bno(?:t|r)?\b[^.;]{0,60}\bbe\s+(?:held\s+)?(?:liable|responsible)\b|\bno\s+liability\b|\bliability\s+exclusion\b", 2.5),
          (r"\b(?:consequential|incidental|indirect|punitive)\b", 1), (r"\blimitation\s+(?:of|on)\s+liability\b", 2),
          (r"\bamounts?\s+(?:actually\s+)?(?:paid|received)\b|\bfees\s+paid\b", 1)),
    _item("payment", "payment terms", r"\bpay(?:ment|able)?s?\b|\bfees?\b|\bpric(?:e|ing)\b|\bcompensation\b|\broyalt\w*",
          (r"\b(?:shall|will|agrees?\s+to)\s+(?:pay|be\s+paid|remit)\b", 3), (r"[$\u20ac\u00a3]\s?\d", 1), (r"\binvoice\w*|\bnet\s+\d+", 1),
          (r"\b(?:fees?|royalt\w+|price|compensation)\b", 1), (r"\bwithin\b[^.;]{0,40}\bdays\b", 1)),
    _item("confidentiality", "confidentiality", r"\bconfiden\w*|\bnon-?disclosure\b",
          (r"\bconfidential\s+information\b", 2), (r"\b(?:not|no)\b[^.;]{0,80}\bdisclos\w*", 2), (r"\bhold\b[^.;]{0,60}\bconfiden\w*", 2)),
    _item("indemnity", "indemnity", r"\bindemn\w*", (r"\bindemnif\w*[^.;]{0,120}\b(?:harmless|against|from)\b", 3), (r"\bindemn\w*", 1)),
    _item("insurance", "insurance", r"\binsur\w*", (r"\b(?:maintain|obtain|carry|provide|procure)\b[^.;]{0,120}\binsurance\b", 3), (r"\binsurance\b", 1), (r"[$]\s?\d", 1)),
    _item("ip", "intellectual property", r"\bintellectual\s+property\b|\bip\b|\bownership\b",
          (r"\b(?:right,?\s+title|ownership|owns?|owned\s+by|sole\s+property)\b", 2), (r"\b(?:intellectual\s+property|patents?|copyrights?|trademarks?)\b", 1), (r"\bwork\s+(?:product|made\s+for\s+hire)\b", 1)),
    _item("exclusivity", "exclusivity", r"\bexclusiv\w*", (r"\b(?:sole\s+and\s+)?exclusive\b[^.;]{0,80}\b(?:right|distributor|license|agent|supplier|provider|basis)\b", 3), (r"\bexclusiv\w*", 1)),
    _item("noncompete", "non-compete", r"\bnon-?compet\w*|\bcompet(?:e|ition)\b", (r"\b(?:not|neither)\b[^.;]{0,160}\bcompet\w*", 3), (r"\bcompet(?:e|ing|itive|itor)\w*", 1)),
    _item("audit", "audit rights", r"\baudit\w*|\binspection\b", (r"\b(?:right|entitled|may|permit)\b[^.;]{0,120}\b(?:audit|inspect|examine)\b", 3), (r"\bbooks\b[^.;]{0,20}\brecords\b", 2)),
    _item("warranty", "warranties", r"\bwarrant\w*", (r"\b(?:represents?|warrants?)\b[^.;]{0,60}\bthat\b", 3), (r"\bwarrant\w*", 1), (r"\bas\s+is\b|\bdisclaim\w*", 1)),
    _item("disputes", "dispute resolution", r"\bdisputes?\b|\barbitrat\w*|\bmediation\b", (r"\b(?:dispute|controversy|claim)\b[^.;]{0,200}\b(?:arbitrat\w*|mediat\w*|courts?|settled|resolved)\b", 3), (r"\barbitrat\w*", 1)),
    _item("force_majeure", "force majeure", r"\bforce\s+majeure\b", (r"\bforce\s+majeure\b|\bacts?\s+of\s+god\b", 3), (r"\bbeyond\b[^.;]{0,40}\bcontrol\b", 2)),
]

MIN_SCORE = 2.5
_OPENING = ("parties", "date")  # stated at the top of a contract, in words that vary a lot
_WINDOW = 420  # characters read together: a clause, or its heading and first sentences


def asked_items(question: str) -> List[Item]:
    """The items the question names, in its order."""
    text = question or ""
    found = []
    for item in ITEMS:
        m = item.asked.search(text)
        if m:
            found.append((m.start(), item))
    keys = {i.key for _, i in found}
    if "convenience" in keys and len(re.findall(r"\bterminat\w*|\bcancel\w*", text, re.I)) < 2:
        found = [(p, i) for p, i in found if i.key != "termination"]  # one mention, the narrower item
    if "date" in keys and not re.search(r"\b(?:term|duration|expir\w*|end\s+date)\b", text, re.I):
        found = [(p, i) for p, i in found if i.key != "term"]
    return [i for _, i in sorted(found, key=lambda x: x[0])]


_BETWEEN = re.compile(r"[^:?\".\u201c\u201d]{0,40}")
_JOIN = re.compile(r"[,;&\n]|\b(?:and|or)\b", re.I)


def listed_count(question: str) -> int:
    """How many items stand together as a list ("the term, renewal and assignment").

    Naming several is not enough: "in the agreement with X and its assigns, may either
    party audit ..." names three and asks about one."""
    text = question or ""
    spots = sorted((m.start(), m.end()) for item in asked_items(text) for m in [item.asked.search(text)])
    best = run = min(1, len(spots))
    for (_, end), (start, _) in zip(spots, spots[1:]):
        gap = text[end:start]
        run = run + 1 if start >= end and _BETWEEN.fullmatch(gap) and _JOIN.search(gap) else 1
        best = max(best, run)
    return best


_SENTENCE_END = re.compile(r"(?<=[a-z0-9)\"\u201d]{2})[.;:]\s+")


def _excerpt(text: str, at: int, size: int) -> Tuple[int, str]:
    """The clause around `at`: from the start of its sentence, about `size` characters."""
    lead_from = max(0, at - 300)
    ends = [m.end() for m in _SENTENCE_END.finditer(text, lead_from, at)]
    start = ends[-1] if ends else (0 if lead_from == 0 else text.find(" ", lead_from, at) + 1 or at)
    end = min(len(text), start + size)
    if end < len(text):
        stops = [m.start() + 1 for m in _SENTENCE_END.finditer(text, min(end, at + 120), end)]
        end = stops[-1] if stops else end
    return start, ("\u2026 " if start else "") + text[start:end].strip() + (" \u2026" if end < len(text) else "")


def find_clauses(blocks: List[Any], item: Item, limit: int = 2, size: int = 800) -> List[Find]:
    """The best places for one item in one contract, best first; [] when nothing looks like it.

    The contract is read as one text: a PDF often splits a clause over several blocks."""
    texts = [b.raw_text or b.normalized_text or "" for b in blocks]
    starts, at = [], 0
    for t in texts:
        starts.append(at)
        at += len(t) + 1
    text = "\n".join(texts)
    hits = sorted((m.start(), m.end(), n, w) for n, (cue, w) in enumerate(item.cues) for m in cue.finditer(text))
    scored = []
    for k, (s, _, _, _) in enumerate(hits):
        near = {}
        for s2, e2, n, w in hits[k:]:
            if s2 > s + _WINDOW:
                break
            if e2 <= s + _WINDOW:
                near[n] = w
        total = sum(near.values())
        if total >= MIN_SCORE:
            scored.append((-total, s))
    out: List[Find] = []
    if item.key in _OPENING and text:
        first = next((o for o, t in zip(starts, texts) if len(t) > 300), 0)
        out.append(Find(item, blocks[bisect_right(starts, first) - 1], first, _excerpt(text, first, size)[1], MIN_SCORE))
        limit += 1
    for total, s in sorted(scored):
        if len(out) >= limit:
            break
        start, excerpt = _excerpt(text, s, size)
        if any(f.start <= s < f.start + len(f.excerpt) - 80 for f in out):
            continue  # already shown
        out.append(Find(item, blocks[bisect_right(starts, s) - 1], start, excerpt, -total))
    return out
