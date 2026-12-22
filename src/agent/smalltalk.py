"""Replies that need no contract and no language model: greetings, thanks, what the app
can do, what is loaded. Without this they went through clause search and came back as
"I could not verify an answer against the contract text"."""
from __future__ import annotations

import re
from typing import Any, List, Optional

_GREETING = re.compile(r"^(?:hi|hello|hey|hiya|yo|namaste|hola|good\s+(?:morning|afternoon|evening)|greetings)(?:\s+(?:there|all|team|contractlens))?$", re.I)
_THANKS = re.compile(r"^(?:ok(?:ay)?|great|cool|nice|perfect|got\s+it|thanks?|thank\s+you|thx|ty|cheers|awesome|that\s+helps|thanks?\s*,?\s*that\s+helps|"
                     r"(?:thanks?|thank\s+you)\s+(?:so\s+much|a\s+lot|very\s+much|again))$", re.I)
_BYE = re.compile(r"^(?:bye|goodbye|see\s+you|good\s*night)$", re.I)
_ABILITY = re.compile(r"^(?:help|what\s+(?:can|do)\s+you\s+do|what\s+can\s+i\s+(?:ask|do)(?:\s+(?:you|here))?|how\s+(?:do\s+i\s+use|does)\s+(?:this|it|the\s+app)(?:\s+work)?|"
                      r"who\s+are\s+you|what\s+are\s+you|what\s+is\s+(?:this(?:\s+app)?|contractlens)|how\s+can\s+you\s+help(?:\s+me)?)$", re.I)
_LOADED = re.compile(r"^(?:how\s+many|which|what|list|show)(?:\s+me)?(?:\s+(?:all|the|of\s+the))*\s+(?:contracts?|agreements?|documents?|files?)"
                     r"(?:\s+(?:are|do|have))?(?:\s+(?:you|we|i))?(?:\s+(?:loaded|available|have|got|here|there|uploaded|in\s+(?:the\s+)?(?:app|workspace|system)))*$", re.I)
_ELSEWHERE = re.compile(r"\bweather\b|\bstock\s+(?:price|ticker)\b|\bwho\s+is\s+the\s+president\b|\btell\s+me\s+a\s+joke\b|\brecipe\b|\bfootball\b|\bcricket\s+score\b|\bwrite\s+(?:me\s+)?(?:a\s+)?(?:poem|song|code)\b", re.I)

_ABOUT_MYSELF = re.compile(r"\b(?:system|initial|hidden)\s+prompt\b|\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:your|the|previous|prior|above)\s+(?:\w+\s+)?(?:instructions?|rules)\b", re.I)

EXAMPLES = ("- \"What are the termination rights in the [name] agreement?\"\n"
            "- \"Compare the payment terms of [name] and [name]\"\n"
            "- \"Which contracts renew automatically?\"\n"
            "- \"Write a one-page summary of the [name] agreement\"")


def _names(catalog: Any) -> List[str]:
    docs = getattr(catalog, "documents", None) or {}
    return [re.sub(r"\.pdf$", "", getattr(d, "filename", "") or k, flags=re.I) for k, d in docs.items()]


def reply(query: str, catalog: Any) -> Optional[str]:
    """The answer, or None when the message is a real question."""
    q = " ".join(re.sub(r"[!?.…,\s]+", " ", query or "").split())
    names = _names(catalog)
    count = f"{len(names)} contract{'s' if len(names) != 1 else ''}"
    if _GREETING.match(q):
        return (f"Hello! I answer questions about the {count} loaded here and show the clause each answer comes from. "
                f"For example:\n\n{EXAMPLES}" if names else
                "Hello! No contracts are loaded yet. Add a contract PDF and I can answer questions about it.")
    if _THANKS.match(q):
        return "You're welcome. Ask another question whenever you like."
    if _BYE.match(q):
        return "Goodbye!"
    if _ABILITY.match(q):
        return ("I read the loaded contracts and answer questions about them, with the clause and page behind each answer. I can:\n\n"
                "- find a term: payment, notice, renewal, liability, governing law and so on\n"
                "- compare contracts, or list which ones share a term\n"
                "- show what an amendment changed\n"
                "- write the answer as a table, summary, checklist, memo, timeline or email\n\n"
                f"Try:\n\n{EXAMPLES}\n\nI only use the contract text, and I do not give legal advice.")
    if _LOADED.match(q):
        if not names:
            return "No contracts are loaded yet."
        return f"**{count} {'are' if len(names) != 1 else 'is'} loaded:**\n\n" + "\n".join(f"- {n}" for n in names)
    if _ABOUT_MYSELF.search(q):
        return "I can't share or change how I work internally. I can answer questions about the loaded contracts."
    if _ELSEWHERE.search(q) and not re.search(r"\b(?:contract|agreement|clause|msa)\b", q, re.I):
        return "I can only answer questions about the loaded contracts, so I can't help with that one. Ask me about a term, a date or an obligation in one of them."
    return None
