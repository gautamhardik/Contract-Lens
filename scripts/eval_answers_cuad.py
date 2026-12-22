"""Answer accuracy on contracts the system was not built on (CUAD v1 test split).

The app is started in process (as scripts/evaluate.py does) with a corpus made only
of sampled CUAD test contracts, printed to PDF. Each question goes through
POST /api/query with the contract selected (as in the UI), and the answer is graded
against the clauses CUAD's lawyers labelled.

Questions: per contract, ordinary questions for clause types the contract has
(answerable), and for some contracts one question about a clause type it does not
have (CUAD found no such clause: the right answer is "the contract does not say" /
"no such clause"). Clause types with a clear answer were chosen: governing law,
dates, term and renewal, termination for convenience, assignment, liability cap,
non-compete, exclusivity, audit, insurance, minimum commitment, warranty.

Grading: a model from a different family than the one answering (Qwen on NVIDIA's
free API by default; EVAL_GRADER_MODEL) reads the question, the labelled clause
text and the app's answer, and rules correct / partially_correct / incorrect /
refused. Its rulings are saved with a reason so they can be checked by hand.

    python scripts/eval_answers_cuad.py --contracts 25 --run-dir <dir> [--grade-only]

Results are written to <run-dir>/answers.jsonl as they come (a rerun skips questions
already answered) and summarised in experiments/evaluation/answer_accuracy_cuad_set1.json (default; set 2: --offset 25 --out …_set2.json).
Needs Data/external/cuad/test.json (see scripts/eval_cuad.py) and NVIDIA_API_KEY.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEMPLATES = {
    "Governing Law": "Which law governs this agreement?",
    "Agreement Date": "What is the date of this agreement?",
    "Effective Date": "When does this agreement take effect?",
    "Expiration Date": "When does this agreement expire, or how long is its initial term?",
    "Renewal Term": "Does this agreement renew after its initial term, and for how long?",
    "Notice Period To Terminate Renewal": "How much notice must be given to stop this agreement from renewing?",
    "Termination For Convenience": "Can a party terminate this agreement for convenience (without cause), and with how much notice?",
    "Anti-Assignment": "Can a party assign this agreement without the other party's consent?",
    "Cap On Liability": "Is liability under this agreement capped, and if so at what amount?",
    "Non-Compete": "Does this agreement restrict a party from competing?",
    "Exclusivity": "Does this agreement grant any exclusive rights or impose exclusivity?",
    "Audit Rights": "Does either party have the right to audit the other's books or records?",
    "Insurance": "What insurance must a party maintain under this agreement?",
    "Minimum Commitment": "Is there a minimum purchase, volume or payment commitment?",
    "Warranty Duration": "How long does the warranty last?",
}
# Clause types where "the contract has no such clause" is a clean, checkable answer.
ABSENT_OK = ["Non-Compete", "Exclusivity", "Audit Rights", "Insurance", "Minimum Commitment",
             "Termination For Convenience", "Cap On Liability", "Warranty Duration"]
GENERIC_PARTY = re.compile(r"^(the\s+)?(company|distributor|licensee|licensor|supplier|customer|client|"
                           r"consultant|contractor|party|parties|vendor|provider|reseller|franchisee)s?$", re.I)

GRADER_SYSTEM = """You grade answers from a contract question-answering system.
You get a question about one contract, the clause text that expert annotators marked as
relevant (or a note that they found no such clause), and the system's answer.

Rules:
- Judge only against the given clause text. Do not use outside knowledge.
- "correct": the answer states what the clause text says on the point asked (key facts
  such as the jurisdiction, date, duration, amount, yes/no and who it applies to are right).
  Extra true detail is fine. Wording may differ.
- "partially_correct": the main point is right but a key fact asked for is missing or
  wrong (e.g. right jurisdiction but wrong notice period when both were asked).
- "incorrect": the main point is wrong, or the answer asserts something the clause
  contradicts, or (when no clause was found) it asserts that such a clause exists and
  describes it.
- "refused": the answer says it could not find or verify an answer, or that the contract
  does not address it.
- When annotators found NO such clause: an answer saying the contract does not contain /
  does not address it is "correct" (not "refused"). An answer quoting a real-looking
  clause is "incorrect" unless the quoted text plainly is not that kind of clause.
Return only JSON: {"verdict": "...", "reason": "<one sentence>"}"""


def load_contracts(n: int, seed: int, offset: int = 0):
    data = json.loads((ROOT / "Data/external/cuad/test.json").read_text(encoding="utf-8"))["data"]
    rng = random.Random(seed)
    order = list(range(len(data)))
    rng.shuffle(order)
    out, skipped = [], 0
    for idx in order:
        item = data[idx]
        para = item["paragraphs"][0]
        if len(para["context"]) > 120_000:  # keep the run within the free API's pace
            continue
        if skipped < offset:  # --offset: a disjoint sample from the same shuffle
            skipped += 1
            continue
        labels = {}
        for qa in para["qas"]:
            cat = qa["id"].split("__")[-1].strip()
            labels[cat] = [a["text"] for a in qa.get("answers", [])]
        parties = [p for p in labels.get("Parties", []) if len(p) > 3 and not GENERIC_PARTY.match(p.strip())]
        out.append({"cuad_index": idx, "title": item["title"], "text": para["context"], "labels": labels,
                    "party": parties[0].strip() if parties else None})
        if len(out) >= n:
            break
    return out


def make_questions(contracts, seed: int, per_contract: int = 2, absent_every: int = 2):
    rng = random.Random(seed + 1)
    qs = []
    for i, c in enumerate(contracts):
        answered = [k for k in TEMPLATES if c["labels"].get(k)]
        absent = [k for k in ABSENT_OK if k in c["labels"] and not c["labels"][k]]
        rng.shuffle(answered)
        rng.shuffle(absent)
        picks = [(k, True) for k in answered[:per_contract]]
        if absent and i % absent_every == 0 and picks:  # every other contract: one absent-clause question
            picks[-1] = (absent[0], False)
        for k, has in picks:
            q = TEMPLATES[k]
            if c["party"]:
                q = f"In the agreement with {c['party']}: {q[0].lower()}{q[1:]}"
            qs.append({"qid": f"{c['cuad_index']:03d}__{k}", "contract": i, "category": k, "has_clause": has,
                       "question": q, "gold": c["labels"].get(k) or []})
    return qs


def build_corpus(contracts, raw_dir: Path):
    from scripts.eval_cuad import text_to_pdf
    raw_dir.mkdir(parents=True, exist_ok=True)
    for i, c in enumerate(contracts):
        name = re.sub(r"[^A-Za-z0-9 &.,'-]", "", c["party"] or c["title"])[:50].strip() or f"contract {i}"
        c["filename"] = f"{i:02d} {name}.pdf"
        pdf = raw_dir / c["filename"]
        if not pdf.exists():
            text_to_pdf(c["text"], pdf)


def ask_all(contracts, questions, run_dir: Path):
    # scripts/eval_cuad.py (imported for its PDF printer) switches the LLM off for its own
    # extraction run; this evaluation needs the live model.
    if os.environ.get("LLM_PROVIDER") == "none":
        del os.environ["LLM_PROVIDER"]
    os.environ.update({
        "CONTRACTLENS_DATA_DIR": str(run_dir / "data"),
        "PRELOAD_CORPUS": "true", "CONTRACTLENS_BLOCKING_STARTUP": "1",
        "CONTRACTLENS_ANSWER_CACHE": "off",  # every question is really asked
        "CONTRACTLENS_DENSE": "lsa",  # what serves today: NVIDIA embeddings are unavailable
        "CONTRACTLENS_ANON_ROLE": "viewer",
        "CONTRACTLENS_QUERY_RATE_LIMIT": "1000", "CONTRACTLENS_QUERY_DAILY_LIMIT": "100000",
        "CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT": "100000",
    })
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")  # the API keys (the app's own lookup starts from the working directory)
    if not os.environ.get("NVIDIA_API_KEY"):
        raise SystemExit("NVIDIA_API_KEY is not set: the answers would come from the offline mode")
    from fastapi.testclient import TestClient
    from src.api.server import app

    out_path = run_dir / "answers.jsonl"
    done = {json.loads(l)["qid"] for l in out_path.read_text(encoding="utf-8").splitlines() if l.strip()} \
        if out_path.exists() else set()
    with TestClient(app, raise_server_exceptions=False) as client:
        docs = client.get("/api/contracts").json()
        docs = docs.get("contracts", docs) if isinstance(docs, dict) else docs
        by_file = {d["filename"]: d["document_id"] for d in docs}
        for n, q in enumerate(questions, 1):
            if q["qid"] in done:
                continue
            doc_id = by_file.get(contracts[q["contract"]]["filename"])
            t = time.time()
            r = client.post("/api/query", json={"query": q["question"], "document_id": doc_id})
            secs = time.time() - t
            try:
                d = r.json()
            except Exception:
                d = {}
            md = d.get("metadata") or {}
            rec = {**q, "document_id": doc_id, "status": r.status_code, "seconds": round(secs, 1),
                   "answer": d.get("answer") or "", "grounding": d.get("grounding_status"),
                   "answer_mode": md.get("answer_mode"), "verified": md.get("verified"),
                   "withheld": md.get("answer_withheld"), "provider": md.get("provider"),
                   "route": md.get("route") or (d.get("trace") or {}).get("route"),
                   "citations": len(d.get("citations") or [])}
            with out_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"[{n}/{len(questions)}] {q['qid']} {rec['grounding']} {rec['answer_mode']} {secs:.0f}s", flush=True)


def grade(run_dir: Path):
    from src.rag.nvidia_provider import NvidiaNIMProvider
    grader = NvidiaNIMProvider(model_name=os.environ.get("EVAL_GRADER_MODEL", "qwen/qwen4-35b-a3b"),
                               timeout_seconds=120, max_retries=3, max_tokens=4000)
    path = run_dir / "answers.jsonl"
    recs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in recs:
        if r.get("verdict"):
            continue
        if r["status"] != 200:
            r["verdict"], r["reason"] = "error", f"HTTP {r['status']}"
            continue
        gold = "\n---\n".join(g[:1500] for g in r["gold"][:4]) if r["has_clause"] else \
            "(The annotators found NO clause of this kind in the contract.)"
        prompt = (f"QUESTION:\n{r['question']}\n\nANNOTATED CLAUSE TEXT ({r['category']}):\n{gold}\n\n"
                  f"SYSTEM ANSWER:\n{r['answer'][:3500]}")
        verdict, reason = "ungraded", ""
        for _ in range(2):
            try:
                raw = grader.generate(GRADER_SYSTEM, prompt, purpose="judge")
                m = re.search(r"\{.*\}", raw, re.S)
                j = json.loads(m.group(0)) if m else {}
                if j.get("verdict") in ("correct", "partially_correct", "incorrect", "refused"):
                    verdict, reason = j["verdict"], j.get("reason", "")
                    break
            except Exception as exc:  # noqa: BLE001
                reason = f"grader error: {exc}"[:200]
        r["verdict"], r["reason"] = verdict, reason
        print(f"{r['qid']}: {verdict} — {reason[:120]}", flush=True)
        path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in recs), encoding="utf-8")
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in recs), encoding="utf-8")
    return recs


def summarise(recs, contracts_n: int, out: Path):
    def rate(rs, v):
        return round(sum(r["verdict"] == v for r in rs) / len(rs), 3) if rs else None

    def block(rs):
        return {"n": len(rs), **{v: rate(rs, v) for v in ("correct", "partially_correct", "incorrect", "refused")},
                "median_seconds": sorted(r["seconds"] for r in rs)[len(rs) // 2] if rs else None}

    ans = [r for r in recs if r["has_clause"]]
    absent = [r for r in recs if not r["has_clause"]]
    verified = [r for r in recs if r.get("verified")]
    shown = [r for r in recs if not r.get("withheld")]
    summary = {
        "date": time.strftime("%Y-%m-%d"), "contracts": contracts_n, "questions": len(recs),
        "grader": os.environ.get("EVAL_GRADER_MODEL", "qwen/qwen4-35b-a3b"),
        "all": block(recs), "clause_present": block(ans), "clause_absent": block(absent),
        "labelled_verified": {**block(verified), "note": "answers the app marked verified"},
        "shown_to_user": {**block(shown), "note": "answers not withheld by the app"},
        "answer_modes": {m: sum(r.get("answer_mode") == m for r in recs) for m in {r.get("answer_mode") for r in recs}},
        "by_category": {c: block([r for r in recs if r["category"] == c])
                        for c in sorted({r["category"] for r in recs})},
        "items": [{k: r.get(k) for k in ("qid", "category", "has_clause", "verdict", "reason", "grounding",
                                         "verified", "withheld", "answer_mode", "seconds")} for r in recs],
    }
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("questions", "all", "clause_present", "clause_absent",
                                               "labelled_verified", "answer_modes")}, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contracts", type=int, default=25)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--offset", type=int, default=0,
                    help="skip the first N contracts of the shuffle (--offset 25 gives a sample disjoint from the default)")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--limit", type=int, default=0, help="ask only the first N questions (pilot)")
    ap.add_argument("--grade-only", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "experiments/evaluation/answer_accuracy_cuad_set1.json"))
    args = ap.parse_args()
    run_dir = Path(args.run_dir)
    contracts = load_contracts(args.contracts, args.seed, args.offset)
    questions = make_questions(contracts, args.seed)
    if args.limit:
        questions = questions[:args.limit]
    print(f"{len(contracts)} contracts, {len(questions)} questions "
          f"({sum(q['has_clause'] for q in questions)} with the clause)", flush=True)
    if not args.grade_only:
        build_corpus(contracts, run_dir / "data" / "raw")
        ask_all(contracts, questions, run_dir)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    recs = grade(run_dir)
    summarise(recs, len(contracts), Path(args.out))


if __name__ == "__main__":
    main()
