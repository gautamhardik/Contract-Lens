"""Accuracy of long answers: summaries, tables and comparisons.

scripts/eval_answers_cuad.py scores short questions about one clause. This one asks for
whole-contract answers on CUAD *training* contracts, which no answer test has used
(scripts/tune_fusion.py used some of them to weight the search).

Each answer is graded twice by a model from another family (Qwen, EVAL_GRADER_MODEL):

- facts: for every item asked for, is what CUAD's lawyers labelled in the answer?
  correct / partly / wrong / missing. Where they found no such clause, "not stated" is
  correct; a described clause is "unlabelled", because the lawyers' labels have gaps, and
  the second check decides whether it is true. A summary is not asked for named items, so
  its missing facts count as coverage, not as errors.
- false statements: with the full text of the contract(s) next to the answer, which
  statements does the contract contradict or not contain?

The rulings are saved with reasons. The grader makes mistakes: read what it flags.

    python scripts/eval_long_answers.py --run-dir <dir> [--contracts 12] [--offset 0] [--grade-only] [--out FILE]
    python scripts/eval_long_answers.py --run-dir <dir> --coverage [--contracts 48]

--coverage makes no model call: it reports how often the labelled clause of an item that
was asked for is in the text the model would get. A clause that is not there can only be
answered with "not stated".

A rerun continues where it stopped. Needs Data/external/cuad/ and NVIDIA_API_KEY.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ITEMS = {  # what is asked for -> CUAD labels that hold it
    "parties": ["Parties"],
    "agreement date": ["Agreement Date", "Effective Date"],
    "term and expiry": ["Expiration Date"],
    "renewal": ["Renewal Term"],
    "governing law": ["Governing Law"],
    "assignment": ["Anti-Assignment"],
    "termination without cause": ["Termination For Convenience"],
    "liability cap": ["Cap On Liability"],
}
TABLE = list(ITEMS)
COMPARE = ["term and expiry", "renewal", "governing law", "assignment", "termination without cause", "liability cap"]
SUMMARY = ["parties", "agreement date", "term and expiry", "governing law"]


def _listed(items):
    return ", ".join(items[:-1]) + " and " + items[-1]


KINDS = {
    "summary": ("Write a summary of this agreement.", SUMMARY),
    "table": (f"Make a table of the {_listed(TABLE)} of this agreement.", TABLE),
    "comparison": (f"Compare the {_listed(COMPARE)} of these two agreements.", COMPARE),
}

VERDICTS = ("correct", "partly", "wrong", "missing", "unlabelled")

FACT_SYSTEM = """You check whether an answer about business contracts contains given facts.
For each numbered fact you get the contract, the item, and the clause text that lawyers labelled
(or a note that they found no such clause). Judge only what the answer says about that item of that contract:
- "correct": the answer states the point of the clause text correctly (jurisdiction, date, duration, who may do
  what, amount). Wording may differ, extra detail is fine, and side points of the clause (such as "binding on
  successors") may be left out. If no clause was found: the answer says so
  ("not stated", "none").
- "partly": the main point is right but a key part (a condition, a number, one of the parties) is missing or wrong.
- "wrong": the answer states something else, or says "not stated" although clause text is given.
- "unlabelled": no clause was found, but the answer describes one.
- "missing": the answer does not mention the item at all.
Return only JSON: {"facts": [{"id": "F1", "verdict": "...", "reason": "<under 25 words>"}]}"""

FALSE_SYSTEM = """You check an answer about business contracts against the full contract text.
Go through every statement of fact in the answer (each sentence, bullet and table cell). List only those that the
contract text contradicts, or that state a contract term, number, date or name the text does not contain.
Rules:
- Search the whole text before listing a statement. Paraphrases, correct inferences and omitted detail are fine.
- "Not stated" is false only if the text does contain that term.
- [***], blanks and "redacted" are the same thing.
- Do not list statements that are correct.
- Give the exact contract words that show the error, or "not in the text".
Return only JSON: {"statements_checked": <number>, "false": [{"statement": "<from the answer>", "contract_says": "<quote>", "why": "<under 25 words>"}]}"""


def load_contracts(n: int, seed: int, offset: int):
    from scripts.eval_answers_cuad import GENERIC_PARTY
    data = json.loads((ROOT / "Data/external/cuad/train_separate_questions.json").read_text(encoding="utf-8"))["data"]
    order = list(range(len(data)))
    random.Random(seed).shuffle(order)
    out = []
    for idx in order:
        para = data[idx]["paragraphs"][0]
        if not 8_000 <= len(para["context"]) <= 30_000:  # the grader reads the whole text
            continue
        labels = {}
        for qa in para["qas"]:  # the train file numbers the variants of a label: "Parties_0", "Parties_1"
            cat = re.sub(r"_\d+$", "", qa["id"].split("__")[-1].strip())
            labels.setdefault(cat, [])
            labels[cat] += [a["text"] for a in qa.get("answers", []) if a["text"] not in labels[cat]]
        if not labels.get("Parties"):
            continue
        parties = [p for p in labels["Parties"] if len(p) > 3 and not GENERIC_PARTY.match(p.strip())]
        out.append({"cuad_index": idx, "title": data[idx]["title"], "text": para["context"], "labels": labels,
                    "party": parties[0].strip() if parties else None})
    return out[offset:offset + n]


def make_questions(contracts):
    qs = []
    for i in range(len(contracts)):
        for kind in ("summary", "table"):
            qs.append({"qid": f"{kind}_{contracts[i]['cuad_index']}", "kind": kind, "contracts": [i]})
    for i in range(0, len(contracts) - 1, 2):
        qs.append({"qid": f"comparison_{contracts[i]['cuad_index']}_{contracts[i + 1]['cuad_index']}",
                   "kind": "comparison", "contracts": [i, i + 1]})
    for q in qs:
        q["question"] = KINDS[q["kind"]][0]
    return qs


class Store:
    """answers.jsonl, rewritten after each change so an interrupted run loses nothing."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.recs = {r["qid"]: r for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())} if path.exists() else {}

    def put(self, rec):
        with self.lock:
            self.recs[rec["qid"]] = rec
            self.path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.recs.values()), encoding="utf-8")


def _app(run_dir: Path, llm: bool):
    if llm:
        os.environ.pop("LLM_PROVIDER", None)  # set to "none" by scripts/eval_cuad.py
    else:
        os.environ["LLM_PROVIDER"] = "none"
    os.environ.update({
        "CONTRACTLENS_DATA_DIR": str(run_dir / "data"), "PRELOAD_CORPUS": "true", "CONTRACTLENS_BLOCKING_STARTUP": "1",
        "CONTRACTLENS_ANSWER_CACHE": "off", "CONTRACTLENS_DENSE": "lsa", "CONTRACTLENS_ANON_ROLE": "viewer",
        "CONTRACTLENS_QUERY_RATE_LIMIT": "1000", "CONTRACTLENS_QUERY_DAILY_LIMIT": "100000",
        "CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT": "100000"})
    from fastapi.testclient import TestClient
    from src.api.server import app
    return TestClient(app, raise_server_exceptions=False)


def _ids(client):
    docs = client.get("/api/contracts").json()
    docs = docs.get("contracts", docs) if isinstance(docs, dict) else docs
    return {d["filename"]: d["document_id"] for d in docs}


def coverage(contracts, questions, run_dir: Path):
    from src.rag import generator
    given, original = [], generator.format_evidence_for_prompt

    def spy(*args, **kwargs):
        out = original(*args, **kwargs)
        given.append(out[0])
        return out

    generator.format_evidence_for_prompt = spy
    plain = lambda t: re.sub(r"\W+", "", t.lower())  # noqa: E731
    rows, lost = {}, []
    with _app(run_dir, llm=False) as client:
        by_file = _ids(client)
        for q in questions:
            if q["kind"] == "summary":
                continue
            given.clear()
            ids = [by_file[contracts[i]["filename"]] for i in q["contracts"]]
            r = client.post("/api/query", json={"query": q["question"], "document_ids": ids,
                                                "document_id": ids[0] if len(ids) == 1 else None})
            if r.status_code != 200 or not given:
                print("no evidence text", q["qid"], r.status_code)
                continue
            text = plain(given[0])
            for i in q["contracts"]:
                for item in KINDS[q["kind"]][1]:
                    gold = [g for k in ITEMS[item] for g in contracts[i]["labels"].get(k, [])]
                    if gold:
                        there = any(plain(g)[:60] in text for g in gold)
                        row = rows.setdefault(q["kind"], {}).setdefault(item, [0, 0])
                        row[0] += there
                        row[1] += 1
                        if not there:
                            lost.append(f"{q['qid']} {contracts[i]['cuad_index']} {item}")
    generator.format_evidence_for_prompt = original
    for kind, items in rows.items():
        print(kind, f"{sum(a for a, _ in items.values())} of {sum(b for _, b in items.values())} labelled clauses reach the model",
              {k: f"{a}/{b}" for k, (a, b) in items.items()})
    print("not given:", "; ".join(lost))


def ask(contracts, questions, store: Store, run_dir: Path, workers: int):
    with _app(run_dir, llm=True) as client:
        by_file = _ids(client)

        def one(q):
            ids = [by_file[contracts[i]["filename"]] for i in q["contracts"]]
            t = time.time()
            r = client.post("/api/query", json={"query": q["question"], "document_ids": ids,
                                                "document_id": ids[0] if len(ids) == 1 else None})
            d = r.json() if r.status_code == 200 else {}
            md = d.get("metadata") or {}
            store.put({**q, "files": [contracts[i]["filename"] for i in q["contracts"]], "status": r.status_code,
                       "seconds": round(time.time() - t, 1), "answer": d.get("answer") or "",
                       "grounding": d.get("grounding_status"), "verified": md.get("verified"),
                       "withheld": md.get("answer_withheld"), "answer_mode": md.get("answer_mode"),
                       "provider": md.get("provider"), "corrected": md.get("corrected_after_check")})
            print(f"asked {q['qid']} {r.status_code} {d.get('grounding_status')} {time.time() - t:.0f}s", flush=True)

        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(one, [q for q in questions if q["qid"] not in store.recs]))


def _json(grader, system, prompt, key):
    from src.rag.nvidia_provider import extract_json_object
    for _ in range(6):
        try:
            data = json.loads(extract_json_object(grader.generate(system, prompt, purpose="judge"), required_key=key) or "{}")
            if isinstance(data.get(key), list):
                return data
        except Exception as exc:  # noqa: BLE001
            print("grader:", str(exc)[:120], flush=True)
            time.sleep(12)  # after repeated failures the provider pauses its calls for 30 s
    return None


def grade(contracts, store: Store, workers: int):
    from src.rag.nvidia_provider import NvidiaNIMProvider
    grader = NvidiaNIMProvider(model_name=os.environ.get("EVAL_GRADER_MODEL", "qwen/qwen4-35b-a3b"),
                               timeout_seconds=150, max_retries=2, max_tokens=4000)

    def one(rec):
        if rec["status"] != 200:
            return
        cs = [contracts[i] for i in rec["contracts"]]
        if "facts" not in rec:
            facts, lines = [], []
            for c in cs:
                for item in KINDS[rec["kind"]][1]:
                    gold = [g for k in ITEMS[item] for g in c["labels"].get(k, [])]
                    if not gold and rec["kind"] == "summary":
                        continue  # nobody asked for it, and there is nothing to report
                    facts.append({"id": f"F{len(facts) + 1}", "contract": c["filename"], "item": item, "has_clause": bool(gold)})
                    text = " | ".join(" ".join(g.split())[:900] for g in gold[:6]) or "(the lawyers found NO such clause)"
                    lines.append(f"F{len(facts)}. Contract: {c['filename']}. Item: {item}. Clause text: {text}")
            res = _json(grader, FACT_SYSTEM, "FACTS:\n" + "\n".join(lines) + f"\n\nQUESTION: {rec['question']}\n\nANSWER:\n{rec['answer'][:9000]}", "facts")
            if res:
                got = {str(f.get("id")): f for f in res["facts"] if isinstance(f, dict)}
                for f in facts:
                    g = got.get(f["id"], {})
                    f["verdict"] = g.get("verdict") if g.get("verdict") in VERDICTS else "ungraded"
                    f["reason"] = str(g.get("reason", ""))[:250]
                rec["facts"] = facts
                store.put(rec)
        if "false" not in rec and not rec.get("withheld"):
            full = "\n\n".join(f"=== CONTRACT {c['filename']} ===\n{c['text']}" for c in cs)
            res = _json(grader, FALSE_SYSTEM, f"{full}\n\n=== END OF CONTRACTS ===\n\nQUESTION: {rec['question']}\n\nANSWER:\n{rec['answer'][:9000]}", "false")
            if res:
                # Now and then it lists a statement only to say that it is correct.
                rec["false"] = [x for x in res["false"] if isinstance(x, dict) and not re.match(r"\W*(correct|true|accurate)\b", str(x.get("why", "")), re.I)]
                rec["statements"] = res.get("statements_checked")
                store.put(rec)
        print("graded", rec["qid"], [f["verdict"][0] for f in rec.get("facts", [])], "false:", len(rec.get("false") or []), flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, list(store.recs.values())))


def summarise(store: Store, out: Path):
    result = {"date": time.strftime("%Y-%m-%d"), "grader": os.environ.get("EVAL_GRADER_MODEL", "qwen/qwen4-35b-a3b")}
    recs = list(store.recs.values())
    for kind in [*KINDS, "all"]:
        rs = [r for r in recs if kind in (r["kind"], "all")]
        facts = [f for r in rs for f in r.get("facts", [])]
        checked = [r for r in rs if "false" in r]
        if not rs:
            continue
        secs = sorted(r["seconds"] for r in rs)
        result[kind] = {
            "answers": len(rs), "facts": len(facts),
            **{v: sum(f["verdict"] == v for f in facts) for v in (*VERDICTS, "ungraded")},
            "answers_without_false_statement": sum(not r["false"] for r in checked), "answers_checked_for_false": len(checked),
            "false_statements_flagged": sum(len(r["false"]) for r in checked),
            "verified": sum(bool(r["verified"]) for r in rs), "withheld": sum(bool(r["withheld"]) for r in rs),
            "median_seconds": secs[len(secs) // 2], "max_seconds": secs[-1]}
    result["by_item"] = {}
    for f in (f for r in recs if r["kind"] != "summary" for f in r.get("facts", [])):
        row = result["by_item"].setdefault(f["item"], {})
        row[f["verdict"]] = row.get(f["verdict"], 0) + 1
    result["items"] = recs
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "items"}, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--contracts", type=int, default=12)
    ap.add_argument("--offset", type=int, default=0, help="skip the first N contracts: an unused sample")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--limit", type=int, default=0, help="ask only the first N questions")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--kinds", default="summary,table,comparison")
    ap.add_argument("--grade-only", action="store_true")
    ap.add_argument("--coverage", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "experiments/evaluation/long_answer_accuracy.json"))
    args = ap.parse_args()
    run_dir = Path(args.run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not args.coverage and not os.environ.get("NVIDIA_API_KEY"):
        raise SystemExit("NVIDIA_API_KEY is not set")
    from scripts.eval_answers_cuad import build_corpus
    contracts = load_contracts(args.contracts, args.seed, args.offset)
    build_corpus(contracts, run_dir / "data" / "raw")
    questions = [q for q in make_questions(contracts) if q["kind"] in args.kinds.split(",")]
    if args.coverage:
        return coverage(contracts, questions, run_dir)
    store = Store(run_dir / "answers.jsonl")
    if not args.grade_only:
        ask(contracts, questions[:args.limit] if args.limit else questions, store, run_dir, args.workers)
    grade(contracts, store, args.workers + 1)
    summarise(store, Path(args.out))


if __name__ == "__main__":
    main()
