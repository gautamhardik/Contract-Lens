"""Extraction accuracy on contracts the rules were never tuned on (CUAD v1).

CUAD (Contract Understanding Atticus Dataset, CC BY 4.0) has 510 commercial contracts
with clause spans labelled by lawyers for 41 categories. This script takes contracts
from CUAD's test split, prints each one to a PDF (CUAD ships text, the app reads PDFs),
runs the app's own reconstruction and extraction on it, and scores the extracted
fields against the lawyers' labels.

It measures the extractors, not the chat answers: those need a live model and about
30 s per question (see scripts/evaluate.py for answer quality on the bundled set).

Data: download https://github.com/TheAtticusProject/cuad/raw/main/data.zip and unzip
it into Data/external/cuad/ (git-ignored). Then:

  python scripts/eval_cuad.py [--limit 60] [--out experiments/evaluation/cuad_results.json]

Scoring, per field (one row per contract):
- governing_law: correct if the extracted jurisdiction appears in the labelled clause;
  a value where the lawyers marked none is a false positive.
- effective_date: correct if the extracted date equals the labelled Effective Date or
  Agreement Date (both parsed to ISO).
- parties: correct if at least one extracted party matches a labelled party name.
- expiration_calendar_date: scored only where the lawyers' label is a calendar date.
- renewal, termination_for_convenience: detection (present / absent) against whether
  the lawyers marked such a clause.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LLM_PROVIDER", "none")

from dateutil import parser as dateparser  # noqa: E402

CUAD_DIR = ROOT / "Data" / "external" / "cuad"
CATEGORIES = {
    "Governing Law": "governing_law",
    "Effective Date": "effective_date",
    "Agreement Date": "agreement_date",
    "Parties": "parties",
    "Renewal Term": "renewal",
    "Expiration Date": "expiration",
    "Termination For Convenience": "termination_for_convenience",
}


def load_cuad(split: str = "test") -> list:
    """Contracts with their labelled spans per category: [{title, text, labels{cat: [spans]}}]."""
    candidates = [CUAD_DIR / f"{split}.json", CUAD_DIR / f"{split}_separate_questions.json", CUAD_DIR / "data" / f"{split}.json", CUAD_DIR / "CUADv1.json"]
    path = next((p for p in candidates if p.exists()), None)
    if path is None:
        raise SystemExit(f"CUAD not found in {CUAD_DIR}; see the module docstring.")
    data = json.loads(path.read_text(encoding="utf-8"))["data"]
    out = []
    for item in data:
        for para in item.get("paragraphs", []):
            labels = defaultdict(list)
            for qa in para.get("qas", []):
                # Test ids end in "__<Category>"; the train file adds "_<n>" per variant.
                cat = re.sub(r"_\d+$", "", qa["id"].split("__")[-1]).strip()
                if cat in CATEGORIES:
                    labels[CATEGORIES[cat]].extend(a["text"] for a in qa.get("answers", []))
            out.append({"title": item.get("title", ""), "text": para["context"], "labels": dict(labels)})
    return out


def text_to_pdf(text: str, path: Path) -> int:
    """Print plain contract text to a Letter-size PDF, paginating as needed.

    Uses PyMuPDF's Story layout, which flows text onto as many pages as it needs.
    (A fixed text box per page silently drops whatever overflows it.)
    """
    import html
    import fitz
    paras = [ln.strip() for ln in text.replace("\r", "").split("\n")]
    body = "".join(f"<p>{html.escape(p)}</p>" if p else "<p>&nbsp;</p>" for p in paras)
    css = "* {font-family: sans-serif; font-size: 9.5pt;} p {margin: 0 0 7pt 0;}"
    story = fitz.Story(html=f"<body>{body}</body>", user_css=css)
    mediabox = fitz.paper_rect("letter")
    where = mediabox + (54, 54, -54, -54)
    writer = fitz.DocumentWriter(str(path))
    more = 1
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    with fitz.open(str(path)) as doc:
        return doc.page_count


DATE_RE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*,?\s+\d{4}\b"
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b",
    re.IGNORECASE)


def iso(value: str):
    """ISO date of a complete date in `value`, else None. Blank templates such as
    "this ___ day of ______, 2004" are not dates (a lenient parser would fill in
    today's month and day)."""
    if not value:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        return value.strip()
    m = DATE_RE.search(value)
    if not m:
        return None
    try:
        return dateparser.parse(m.group(0), fuzzy=True).date().isoformat()
    except (ValueError, OverflowError, TypeError, AttributeError):
        return None


def all_dates(value: str) -> set:
    from src.temporal.dates import find_dates
    return {d for _, _, d in find_dates(" ".join((value or "").split()))}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()


def tokens(s: str) -> set:
    stop = {"inc", "llc", "ltd", "corp", "corporation", "company", "co", "the", "a", "and", "of", "limited", "plc", "lp", "l", "p"}
    return {t for t in norm(s).split() if t not in stop and len(t) > 1}


def party_match(extracted: list, gold: list) -> bool:
    for e in extracted:
        te = tokens(e)
        for g in gold:
            tg = tokens(g)
            if te and tg and len(te & tg) / min(len(te), len(tg)) >= 0.6:
                return True
    return False


class Score:
    def __init__(self):
        self.tp = self.fp = self.fn = self.tn = 0
        self.wrong = 0  # value given where a value was expected, but the wrong one

    def add(self, predicted: bool, expected: bool, correct: bool = True):
        if expected and predicted and correct:
            self.tp += 1
        elif expected and predicted:
            self.wrong += 1
        elif expected:
            self.fn += 1
        elif predicted:
            self.fp += 1
        else:
            self.tn += 1

    def as_dict(self):
        n = self.tp + self.fp + self.fn + self.tn + self.wrong
        given = self.tp + self.fp + self.wrong
        expected = self.tp + self.fn + self.wrong
        return {
            "contracts": n,
            "correct_values": self.tp, "wrong_values": self.wrong, "missed": self.fn,
            "false_positives": self.fp, "true_negatives": self.tn,
            "precision": round(self.tp / given, 3) if given else None,
            "recall": round(self.tp / expected, 3) if expected else None,
            "accuracy": round((self.tp + self.tn) / n, 3) if n else None,
        }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "evaluation" / "cuad_results.json"))
    args = ap.parse_args()

    from src.ingestion.reconstructor import StructuralReconstructor
    from src.ingestion.extractor import ContractIntelligenceExtractor

    contracts = load_cuad(args.split)
    contracts.sort(key=lambda c: c["title"])  # deterministic sample
    contracts = contracts[: args.limit]
    recon, extractor = StructuralReconstructor(), ContractIntelligenceExtractor()
    scores = defaultdict(Score)
    rows, errors = [], []
    t_start = time.time()

    with tempfile.TemporaryDirectory() as tmp:
        for i, c in enumerate(contracts, start=1):
            pdf = Path(tmp) / f"cuad_{i:03d}.pdf"
            try:
                pages = text_to_pdf(c["text"], pdf)
                doc = recon.reconstruct_document(str(pdf), f"cuad_{i:03d}")
                intel = extractor.extract(doc)
            except Exception as exc:  # a crash on real-world input is itself a finding
                errors.append({"title": c["title"], "error": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            lab = c["labels"]
            row = {"title": c["title"], "pages": pages}

            # Governing law
            gl = intel.governing_law
            gl_val = (gl.normalized_value or gl.raw_value or "") if gl.is_found else ""
            gold_gl = " ".join(lab.get("governing_law", []))
            gl_ok = bool(gl_val) and norm(gl_val.replace("State of", "")) in norm(gold_gl)
            scores["governing_law"].add(bool(gl_val), bool(gold_gl), gl_ok)
            row["governing_law"] = {"extracted": gl_val, "gold": gold_gl[:160], "ok": gl_ok}

            # Effective date (Effective Date or Agreement Date label)
            ed = intel.effective_date
            ed_val = iso((ed.normalized_value or ed.raw_value or "") if ed.is_found else "")
            gold_dates = {d for d in (iso(s) for s in lab.get("effective_date", []) + lab.get("agreement_date", [])) if d}
            scores["effective_date"].add(bool(ed_val), bool(gold_dates), ed_val in gold_dates)
            row["effective_date"] = {"extracted": ed_val, "gold": sorted(gold_dates), "ok": ed_val in gold_dates}

            # Parties
            names = [p.name for p in intel.parties]
            gold_parties = lab.get("parties", [])
            p_ok = party_match(names, gold_parties)
            scores["parties"].add(bool(names), bool(gold_parties), p_ok)
            row["parties"] = {"extracted": names[:4], "gold": gold_parties[:4], "ok": p_ok}

            # Detection fields
            ren = intel.renewal_language
            scores["renewal"].add(bool(ren.is_found), bool(lab.get("renewal")))
            # The extractor reports a calendar end date only. CUAD's "Expiration Date" label
            # also covers relative terms ("five years after the Effective Date"), so only
            # labels that are themselves calendar dates are scored.
            exp = intel.expiration_date
            exp_val = iso((exp.normalized_value or exp.raw_value or "") if exp.is_found else "")
            # A label is often the whole term clause ("commencing January 1, 2008 and
            # ending on December 31, 2008"): every complete date in it counts.
            gold_exp = {d for s in lab.get("expiration", []) for d in all_dates(s)}
            scores["expiration_calendar_date"].add(bool(exp_val), bool(gold_exp), exp_val in gold_exp)
            tn = intel.termination_notice
            conv = bool(tn and tn.is_found and tn.normalized_value
                        and "convenien" in (tn.normalized_value.termination_type or "").lower())
            scores["termination_for_convenience"].add(conv, bool(lab.get("termination_for_convenience")))
            rows.append(row)
            print(f"[{i}/{len(contracts)}] {c['title'][:60]} ({pages} p)", flush=True)

    result = {
        "dataset": f"CUAD v1, split '{args.split}', first {len(contracts)} contracts by title",
        "seconds": round(time.time() - t_start, 1),
        "errors": errors,
        "scores": {k: v.as_dict() for k, v in sorted(scores.items())},
        "rows": rows,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"scores": result["scores"], "errors": len(errors), "seconds": result["seconds"]}, indent=2))


if __name__ == "__main__":
    main()
