"""Answer formats a user can ask for ("as a table", "write a memo", "give me a checklist").

The format is detected from the question and only that format's instruction is added
to the prompt, so ordinary questions do not pay for a long instruction list on a
rate-limited free model. A format never relaxes the grounding rules: every format is
built only from the contract evidence, and missing facts are stated as not established.

The catalogue follows common contract-management deliverables (contract abstract,
obligations register, key-dates calendar, risk register, legal memo in IRAC order)
plus everyday forms (table, Q&A, summary, essay, email, slides, CSV).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Pattern


@dataclass(frozen=True)
class AnswerFormat:
    name: str
    label: str
    pattern: Pattern[str]
    instruction: str


def _p(expr: str) -> Pattern[str]:
    return re.compile(expr, re.IGNORECASE)


# Order matters: the first matching entries win (most specific first).
FORMATS: List[AnswerFormat] = [
    AnswerFormat("memo", "Legal memo", _p(r"\b(legal\s+)?memo(randum)?\b|\birac\b|\bcreac\b"),
        "Write a short legal memo: \"### Question\", \"### Short answer\" (one or two sentences, bottom line first), "
        "\"### Relevant clauses\" (each clause with its section and a brief quote), \"### Analysis\" (apply the clauses "
        "to the question: issue, rule, application), \"### Conclusion\". Base every step on the evidence; do not cite "
        "law that is not in the contract."),
    AnswerFormat("abstract", "Contract abstract", _p(r"\b(contract\s+)?abstract\b|\bterm\s*sheet\b|\bfact\s*sheet\b|\bcheat\s*sheet\b|\bkey\s+terms\b|\bat\s+a\s+glance\b"),
        "Write a contract abstract as a two-column markdown table (| Term | Detail |) with one row each for: parties "
        "and roles, contract type, effective date, term and renewal, termination rights and notice, payment terms, "
        "governing law, liability / indemnity, confidentiality, and other notable terms. Put the section number in "
        "each detail. Write \"Not stated in the contract\" for a row the evidence does not cover."),
    AnswerFormat("risk_register", "Risk register", _p(r"\brisk\s+(register|matrix|assessment|analysis|review)\b|\bred\s+flags?\b|\brisks?\b.*\b(table|list)\b"),
        "Write a risk register as a markdown table: | Risk | Clause (section) | Why it matters | Severity | Point to "
        "check |. Severity is High / Medium / Low and is your assessment of the clause wording; say so in one line "
        "under the table. Only list risks that arise from clauses in the evidence."),
    AnswerFormat("obligations", "Obligations register", _p(r"\bobligations?\s+(register|matrix|tracker|list|table)\b|\bwho\s+(must|has\s+to|needs\s+to)\s+do\s+what\b|\braci\b|\bresponsibilit(y|ies)\s+matrix\b"),
        "Write an obligations register as a markdown table: | Party | Obligation | Deadline / trigger | Section |, "
        "one row per obligation, grouped by party. Keep 'shall' (must) distinct from 'may' (can)."),
    AnswerFormat("timeline", "Timeline", _p(r"\btime\s*line\b|\bkey\s+dates\b|\bcalendar\b(?!\s+(?:days?|months?|years?|quarters?|weeks?))|\bchronolog\w*\b|\bschedule\s+of\s+(dates|deadlines)\b|\ball\s+(the\s+)?deadlines\b"),
        "Write a timeline as a markdown table | Date or trigger | Event | Section |, in date order; relative "
        "deadlines (\"30 days after invoice\") go in order of when they would fall."),
    AnswerFormat("comparison", "Comparison", _p(r"\bcompar\w*\b|\bside[\s-]+by[\s-]+side\b|\bversus\b|\bvs\.?\b|\bdifferences?\s+between\b|\bhow\s+do(es)?\s+\w+.*\bdiffer\b"),
        "Compare as a markdown table with one column per contract or item and one row per term; then two or three "
        "bullets on the differences that matter most. Write \"Not stated\" where a contract is silent."),
    AnswerFormat("table", "Table", _p(r"\b(in|as|into)\s+(a\s+)?table\b|\btabular\b|\btabulate\b|\b(?:make|turn|convert|put|show)\s+(?:it|that|this|them|these)?\s*(?:into|in|as)?\s*a\s+table\b|\btable\s+(of|with|format)\b"),
        "Answer as a markdown table (header row, then a |---| separator row), with a one-sentence lead-in above it."),
    AnswerFormat("faq", "Q&A", _p(r"\bq\s*&\s*a\b|\bq\s+and\s+a\b|\bfaqs?\b|\bquestions?\s+and\s+answers?\b|\bquestion[\s-]+answer\b"),
        "Write 4–8 question-and-answer pairs a reader of this contract would ask, each as \"**Q:** ...\" on one line and "
        "\"**A:** ...\" on the next, separated by a blank line. Answers are one to three sentences with the section."),
    AnswerFormat("checklist", "Checklist", _p(r"\bcheck\s*list\b|\bdue\s+diligence\b|\bto[\s-]*do\s+list\b|\bwhat\s+(should|do)\s+i\s+check\b"),
        "Write a checklist: each item on its own line as \"- [ ] \" followed by the action and its section. Group "
        "items under \"### \" headings if there are more than eight."),
    AnswerFormat("steps", "Step-by-step", _p(r"\bstep[\s-]+by[\s-]+step\b|\bsteps\s+(to|for)\b|\bprocess\s+(to|for)\b|\bprocedure\b|\bhow\s+(do|can|would)\s+(i|we)\s+(terminate|renew|cancel|exit|give\s+notice|dispute|assign)\b"),
        "Write the procedure as a numbered list (\"1. \", \"2. \" ..., each step on its own line) in the order the contract requires, with the "
        "notice period, form of notice and section for each step."),
    AnswerFormat("executive_summary", "Executive summary", _p(r"\bexecutive\s+summary\b|\bbriefing\b|\bbrief\s+(me|for)\b|\bfor\s+(my|the)\s+(boss|manager|ceo|board|leadership)\b"),
        "Write an executive summary: a bold one-sentence bottom line, then \"### Key points\" (3–5 bullets), then "
        "\"### Watch-outs\" (1–3 bullets on deadlines, liabilities or unusual terms). No more than 200 words."),
    AnswerFormat("tldr", "One-line answer", _p(r"\btl;?\s*dr\b|\bone[\s-]+(line|sentence)\b|\bin\s+a\s+(sentence|nutshell)\b|\bshort\s+answer\b"),
        "Answer in a single sentence with the key fact in bold and its section."),
    AnswerFormat("summary", "Summary", _p(r"\bsummar(y|ise|ize|ies)\b|\boverview\b|\bgist\b|\brecap\b"),
        "Write a summary: one sentence on what the contract or clause is, then 3–6 bullets with the key terms and "
        "their sections."),
    AnswerFormat("bullets", "Key points", _p(r"\bbullet(ed)?\s*(points?|list)?\b|\bkey\s+(points|takeaways)\b|\btakeaways\b|\bhighlights\b|\bpoints\s+form\b"),
        "Answer as 3–8 \"- \" bullets, each one fact with its section, after a one-sentence lead-in."),
    AnswerFormat("report", "Report", _p(r"\breport\b|\bwrite[\s-]*up\b|\bdetailed\s+analysis\b"),
        "Write a report with \"### Summary\" (two or three sentences), \"### Key terms\" (a table where useful), "
        "\"### Obligations and deadlines\", \"### Risks and points to check\", and \"### Open questions\" (what the "
        "evidence does not settle). Each section grounded in the evidence with section numbers."),
    AnswerFormat("essay", "Essay", _p(r"\bessay\b|\bnarrative\b|\bin\s+prose\b|\bparagraph\s+form\b|\bwrite\s+(a\s+)?(few\s+)?paragraphs?\b"),
        "Write well-formed paragraphs (an introduction, two to four body paragraphs, a conclusion) without bullets or "
        "tables, citing sections in the text."),
    AnswerFormat("plain_english", "Plain English", _p(r"\bplain\s+(english|language)\b|\bsimple\s+(terms|words|language)\b|\blay(man|person)'?s?\b|\bexplain\s+like\b|\beli5\b|\bnon[\s-]?lawyer\b"),
        "Explain in plain English for a non-lawyer: short sentences, everyday words, legal terms explained in "
        "brackets the first time, and an example of what the clause means in practice where it helps."),
    AnswerFormat("glossary", "Glossary", _p(r"\bglossary\b|\bdefined\s+terms\b|\bdefinitions\b|\bwhat\s+do\s+the\s+terms\s+mean\b"),
        "Write a glossary as a two-column table | Term | Meaning in this contract (section) |, alphabetical, using the "
        "contract's own definitions."),
    AnswerFormat("negotiation", "Negotiation points", _p(r"\bnegotiat\w*\b|\bpoints\s+to\s+(raise|push\s+back)\b|\bquestions\s+to\s+ask\b|\bredline\s+suggest\w*\b"),
        "List negotiation points as a table | Clause (section) | Current wording | Why raise it | Possible ask |. "
        "Current wording comes from the evidence; the asks are suggestions, labelled as such in a line under the table."),
    AnswerFormat("email", "Email / letter", _p(r"\bemail\b|\be-mail\b|\bletter\b(?!\s+of\s+(?:credit|intent|comfort))|\bdraft\s+(a\s+)?(notice|message|reply)\b|\bnotice\s+letter\b"),
        "Draft a short email or letter (Subject line, greeting, two or three short paragraphs, sign-off placeholder "
        "[Your name]) that relies only on the contract terms in the evidence and cites their sections. Use "
        "placeholders like [date] for facts the evidence does not give."),
    AnswerFormat("slides", "Slide outline", _p(r"\bslides?\b|\bpresentation\b|\bdeck\b|\bpowerpoint\b|\bppt\b"),
        "Write a slide outline: each slide as \"### Slide N: Title\" followed by 2–4 bullets; 4–7 slides."),
    AnswerFormat("csv", "CSV / JSON", _p(r"\bcsv\b|\bjson\b|\bexcel\b|\bspreadsheet\b|\bexport\s+(?:as|to|it|this|the\s+(?:table|data|list))\b"),
        "Give the data as a fenced code block (```csv or ```json) with a header row / clear keys, one record per item, "
        "each CSV value that contains a comma in double quotes, "
        "after a one-sentence lead-in. Include a 'section' column or key."),
]

_LANGUAGE = _p(r"\b(?:in|into|translate(?:d)?\s+(?:it\s+)?(?:to|into))\s+(spanish|french|german|hindi|portuguese|italian|"
               r"japanese|chinese|korean|arabic|dutch|russian|turkish|bengali|marathi|tamil|telugu|gujarati|urdu|indonesian)\b")


# Formats that describe a whole contract: they need its extracted key facts (parties,
# dates, governing law, payment, notice) as well as the passages a search finds.
DOCUMENT_FORMATS = {"abstract", "report", "summary", "executive_summary", "memo", "risk_register",
                    "faq", "slides", "timeline", "checklist", "essay", "csv", "bullets"}


# What to search for when a whole-contract format names no topic of its own.
_WHOLE_CONTRACT_TERMS = ("term termination notice renew payment fees invoice liability indemnify confidential "
                         "governing law services obligations")
_FORMAT_TERMS = {"glossary": "definitions defined terms means shall mean has the meaning",
                 "negotiation": "liability indemnify termination payment warranty exclusive renew notice"}


def topic_terms(query: str, stripped: str) -> str:
    """Search words for a request such as "write a report on the Acme agreement", whose
    own words only name the contract; "" when the question already has a topic."""
    from src.retrieval.clause_terms import second_search_query
    names = [f.name for f in detect_formats(query)]
    for n in names:
        if n in _FORMAT_TERMS:
            return _FORMAT_TERMS[n]
    if any(n in DOCUMENT_FORMATS or n in ("comparison", "tldr", "executive_summary", "summary", "bullets") for n in names) \
            and not second_search_query(stripped):
        return _WHOLE_CONTRACT_TERMS
    return ""


_TABLE_FORMATS = {"abstract", "risk_register", "obligations", "timeline", "comparison", "table", "glossary", "negotiation"}


def missing_structure(query: str, answer: str) -> Optional[str]:
    """What a requested format still lacks ("a markdown table"), or None."""
    names = {f.name for f in detect_formats(query)}
    if names & _TABLE_FORMATS and "csv" not in names and not re.search(r"^\s*\|.*\|\s*\n\s*\|[\s:|-]+\|", answer or "", re.M):
        return "the markdown table (header row, |---| row, then one row per item)"
    if "checklist" in names and "- [ ]" not in (answer or ""):
        return 'the checklist items, each starting with "- [ ] "'
    if "csv" in names and "```" not in (answer or ""):
        return "the fenced ```csv or ```json block"
    return None


_MONEY_HEAD = re.compile(r"^(?:[$\u20ac\u00a3]|US\$|USD\s*)?\s*\d{1,3}$")
_COMPANY_TAIL = re.compile(r"^(?:Inc|LLC|L\.L\.C|Ltd|Limited|Corp|Co|L\.P|N\.A|S\.A|GmbH|Pty)\b\.?", re.IGNORECASE)


def _rejoin(row: List[str]) -> List[str]:
    """Undo splits a person can see: "$2" "000" "000" is one amount, "Acme" "Inc." one name."""
    out: List[str] = []
    for cell in (c.strip() for c in row):
        if out and re.fullmatch(r"\d{3}(?:\.\d+)?", cell) and _MONEY_HEAD.match(out[-1].split(",")[0]) and (
                re.fullmatch(r"(?:\D*\d{1,3})(?:,\d{3})*", out[-1])):
            out[-1] += "," + cell
        elif out and _COMPANY_TAIL.match(cell):
            out[-1] += ", " + cell
        else:
            out.append(cell)
    return out


def repair_csv(text: str) -> str:
    """Quote values in ```csv blocks whose commas split them into extra columns.

    Amounts and company names are put back together first. What is still too long is
    joined into the one column that holds sentences; when that is not clear the block is
    left as the model wrote it, because a tidy table with shifted values is worse."""
    import csv
    import io

    def fix(m: "re.Match[str]") -> str:
        rows = [r for r in csv.reader(io.StringIO(m.group(1).strip()), skipinitialspace=True) if r]
        if len(rows) < 2 or all(len(r) == len(rows[0]) for r in rows):
            return m.group(0)
        n = len(rows[0])
        body = [r if len(r) <= n else _rejoin(r) for r in rows[1:]]
        prose = [i for i, h in enumerate(rows[0]) if re.search(
            r"terms?\b|descri|detail|note|text|obligation|clause|condition|summary|requirement|meaning|comment|risk|action", h, re.I)]
        fixed = [rows[0]]
        for r in body:
            if len(r) > n:
                if len(prose) != 1:
                    return m.group(0)
                k, extra = prose[0], len(r) - n
                r = r[:k] + [", ".join(r[k:k + extra + 1])] + r[k + extra + 1:]
            fixed.append(r + [""] * (n - len(r)))
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows(fixed)
        return f"```csv\n{out.getvalue()}```"

    return re.sub(r"```csv\s*\n(.*?)```", fix, text or "", flags=re.S)


def unroll_steps(text: str) -> str:
    """Put a numbered list written on one line ("1. Do A. 2. Do B. 3. Do C.") on separate lines."""
    out = []
    for line in (text or "").split("\n"):
        marks = [m for m in re.finditer(r"(?:^|(?<=[.;:)]\s))(\d{1,2})\.\s+(?=[A-Z*])", line)]
        nums = [int(m.group(1)) for m in marks]
        dashes = [m.start() for m in re.finditer(r"(?<=[.:;)])\s-\s+(?=[A-Z*\"])", line)]
        if "|" not in line and not nums and len(dashes) >= 2:
            cuts = dashes + [len(line)]
            if line[:cuts[0]].strip():
                head = line[:cuts[0]].strip()
                out += [head] if head.startswith("- ") else [head, ""]
            out += [line[a:b].strip() for a, b in zip(cuts, cuts[1:])]
        elif "|" not in line and len(nums) >= 3 and nums == list(range(nums[0], nums[0] + len(nums))):
            cuts = [m.start() for m in marks] + [len(line)]
            if line[:cuts[0]].strip():
                out += [line[:cuts[0]].strip(), ""]
            out += [line[a:b].strip() for a, b in zip(cuts, cuts[1:])]
        else:
            out.append(line)
    return "\n".join(out)


def table_from_claims(claims, evidence_map) -> str:
    """The model's checked statements as a table, for a table answer that came without one."""
    rows = []
    for c in claims:
        spans = [evidence_map[e] for e in c.evidence_ids if e in evidence_map]
        where = "; ".join(dict.fromkeys(f"p. {s.page_number}" for s in spans)) or "—"
        rows.append(f"| {' '.join(c.text.replace('|', '/').split())} | {where} |")
    return "| What the contract says | Page |\n|---|---|\n" + "\n".join(rows)


def needs_listed_claims(query: str) -> bool:
    """Formats whose text cannot carry evidence ids next to each fact: data blocks, and
    answers in another language (the checks compare wording with the contract's own)."""
    return bool(_LANGUAGE.search(query or "")) or any(f.name == "csv" for f in detect_formats(query))


def wants_contract_facts(query: str) -> bool:
    return any(f.name in DOCUMENT_FORMATS for f in detect_formats(query))


def detect_formats(query: str, limit: int = 2) -> List[AnswerFormat]:
    """The formats a question asks for, most specific first (at most `limit`)."""
    found: List[AnswerFormat] = []
    for fmt in FORMATS:
        if fmt.pattern.search(query or "") and fmt not in found:
            found.append(fmt)
        if len(found) >= limit:
            break
    return found


def format_instruction(query: str) -> Optional[str]:
    """The ANSWER FORMAT block for the prompt, or None for an ordinary question."""
    found = detect_formats(query)
    parts = [f"- {f.label}: {f.instruction}" for f in found]
    if any(f.name in ("risk_register", "obligations", "glossary", "negotiation", "abstract", "table") for f in found):
        parts.append("- Length: at most 12 rows, the most important first; if there are more, say so in one line under "
                     "the table. The table itself must be inside \"answer\", not only in the claims.")
    lang = _LANGUAGE.search(query or "")
    if lang:
        parts.append(f"- Language: write the \"answer\" in {lang.group(1).title()}. Keep each claim's \"text\" in the "
                     "contract's own language and wording so it can be checked against the clauses.")
    if not parts:
        return None
    return "ANSWER FORMAT requested by the user (follow it; the grounding rules still apply):\n" + "\n".join(parts)


_FILLER = _p(r"\b(?:please|can\s+you|could\s+you|give\s+me|show\s+me|tell\s+me|show|list|write|draft|build|create|make|prepare|produce|"
             r"generate|turn|convert|put|present|provide|short|brief|quick|detailed|full|simple|one|an?|"
             r"as|in|into|of|for|on|with|format|form|style|version|now|then|it|that|this)\b")


def search_query(query: str) -> str:
    """The question with its format request removed, for search: "Draft a short legal
    memo on whether X can terminate early" -> "whether X can terminate early". Format
    words otherwise pull up passages that merely contain "memo" or "table". A follow-up
    rewritten as "<question> (<format request>)" loses the bracketed part."""
    q = re.sub(r"\s*\([^()]*\)\s*$", "", query or "")  # "(make that a table)"
    if not detect_formats(q):
        return q.strip() or (query or "").strip()
    spans = []
    for fmt in FORMATS:
        spans += [m.span() for m in fmt.pattern.finditer(q)]
    for m in _LANGUAGE.finditer(q):
        spans.append(m.span())
    out = q
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + " " + out[b:]
    out = re.sub(r"\b(?:the|a|an)\s+(?=(?:of|for|on)\b)", " ", out, flags=re.I)  # "the  of" left behind
    # drop filler left around the removed format words ("give me a", "show the", "as a")
    lead = re.compile(r"^\W*(?:" + _FILLER.pattern + r"|the)\b\W*", re.I)
    tail = re.compile(r"\W*\b(?:" + _FILLER.pattern + r"|the)\W*$", re.I)
    prev = None
    while prev != out:
        prev = out
        out = lead.sub("", out, count=1)
        out = tail.sub("", out, count=1)
    stripped = " ".join(out.split()).strip(" ,.:;")
    return stripped if len(re.findall(r"[A-Za-z]{3,}", stripped)) >= 2 else q.strip()
