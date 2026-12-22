"""Retrieval check: does search put the right passage in the top results?

Two question sets:
1. CUAD v1 test split (102 contracts the system was not built on). For every
   contract and clause type that lawyers labelled, the query is CUAD's own plain
   description of that clause type ("Which state/country's law governs the
   interpretation of the contract?"). A result counts as a hit when one of the top-k
   chunks contains a labelled span. Contracts are printed to PDF and run through the
   app's own reconstruction and chunking (see scripts/eval_cuad.py).
2. The bundled 40-question benchmark (experiments/evaluation), on the sample PDFs.

Each set is scored with BM25 alone and with BM25 + LSA hybrid fusion, for four
settings: plain BM25, + stemming, + scoped IDF (word rarity judged within the
contracts searched), + dropping the scoped contracts' name words from the query
(hybrid only; both sides, or the dense side only; PDFs are named after their
first party for this). CUAD questions are also asked "named": prefixed with the
contract's first labelled party ("In the agreement with <party>, ..."), as users ask. Needs Data/external/cuad/test.json (see scripts/eval_cuad.py).

    python scripts/eval_retrieval.py [--limit 102] [--out experiments/evaluation/retrieval_results.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.eval_cuad import CUAD_DIR, text_to_pdf  # noqa: E402


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def load_questions(limit: int, split: str = "test"):
    name = {"test": "test.json", "train": "train_separate_questions.json"}[split]
    data = json.loads((CUAD_DIR / name).read_text(encoding="utf-8"))["data"][:limit]
    contracts = []
    for item in data:
        para = item["paragraphs"][0]
        qs, party = [], None
        for qa in para["qas"]:
            if party is None and re.search(r"__Parties(_\d+)?$", qa["id"]) and qa.get("answers"):
                party = qa["answers"][0]["text"].strip()
            spans = [a["text"] for a in qa.get("answers", []) if len(_norm(a["text"])) >= 12]
            if not spans:
                continue
            category = re.sub(r"_\d+$", "", qa["id"].split("__")[-1])
            details = qa["question"].split("Details:")[-1].strip()
            qs.append({"category": category, "query": details, "gold": [_norm(s)[:80] for s in spans]})
        contracts.append({"title": item["title"], "text": para["context"], "questions": qs, "party": party})
    return contracts


def build_chunks(contracts):
    from src.ingestion.reconstructor import StructuralReconstructor
    from src.retrieval.chunking import SectionAwareChunker
    recon, chunker, chunks = StructuralReconstructor(), SectionAwareChunker(), []
    with tempfile.TemporaryDirectory() as tmp:
        for i, c in enumerate(contracts):
            # Named after the first party, as uploaded contracts usually are
            # ("Acme - Example Services Agreement.pdf"); needed for scoped name dropping.
            stem_name = re.sub(r"[^A-Za-z0-9 &.,'-]", "", c["party"] or f"contract {i}")[:60].strip() or f"contract {i}"
            pdf = Path(tmp) / f"{i:03d} {stem_name} agreement.pdf"
            text_to_pdf(c["text"], pdf)
            c["doc_id"] = f"cuad_{i:03d}"
            chunks.extend(chunker.chunk(recon.reconstruct_document(str(pdf), c["doc_id"])))
    return chunks


DENSE = "lsa"  # set from --dense: "lsa" or "local:<engine>:<model id>"


def retrievers(chunks, stem_words: bool, scoped_idf: bool, drop_names="off"):
    import os
    import tempfile
    os.environ["CONTRACTLENS_SCOPED_QUERY_NAMES"] = {True: "on", False: "off"}.get(drop_names, drop_names)
    if DENSE.startswith("local:"):
        from src.retrieval.fusion import HybridRRFRetriever
        from src.retrieval.lexical import BM25Retriever
        from src.retrieval.local_dense import LocalEmbeddingRetriever
        bm25 = BM25Retriever(chunks, stem_words=stem_words, scoped_idf=scoped_idf)
        dense = LocalEmbeddingRetriever(model=DENSE[len("local:"):],
                                        cache_dir=Path(tempfile.gettempdir()) / "contractlens_eval_embeddings")
        dense.index(chunks)
        return {"bm25": bm25, "hybrid_" + DENSE.rsplit("/", 1)[-1]: HybridRRFRetriever(
            lexical_retriever=bm25, dense_retriever=dense, rrf_k=60),
            "dense_only_" + DENSE.rsplit("/", 1)[-1]: dense}
    from src.retrieval.dense import LSADenseRetriever
    from src.retrieval.fusion import HybridRRFRetriever
    from src.retrieval.lexical import BM25Retriever
    bm25 = BM25Retriever(chunks, stem_words=stem_words, scoped_idf=scoped_idf)
    dense = LSADenseRetriever(n_components=min(30, max(2, len(chunks))), random_state=42)  # as the app
    dense.index(chunks)
    return {"bm25": bm25, "hybrid_lsa": HybridRRFRetriever(lexical_retriever=bm25, dense_retriever=dense, rrf_k=60)}


def score_cuad(contracts, retriever, named=False, k_values=(1, 3, 5, 10)):
    hits = {k: 0 for k in k_values}
    rr, n, per_cat = 0.0, 0, {}
    for c in contracts:
        for q in c["questions"]:
            query = q["query"]
            if named:
                if not c["party"]:
                    continue
                query = f"In the agreement with {c['party']}, {query[0].lower()}{query[1:]}"
            res = retriever.retrieve(query, top_k=max(k_values), filter_doc_ids=[c["doc_id"]])
            rank = next((i + 1 for i, (ch, _) in enumerate(res)
                         if any(g in _norm(ch.text) for g in q["gold"])), None)
            n += 1
            for k in k_values:
                hits[k] += bool(rank and rank <= k)
            rr += 1.0 / rank if rank else 0.0
            cat = per_cat.setdefault(q["category"], [0, 0])
            cat[0] += bool(rank and rank <= 5)
            cat[1] += 1
    out = {f"recall@{k}": round(hits[k] / n, 3) for k in k_values}
    out.update(mrr=round(rr / n, 3), questions=n)
    out["recall@5_by_category"] = {c: round(h / t, 3) for c, (h, t) in sorted(per_cat.items())}
    return out


def benchmark_chunks():
    from experiments.retrieval.run_retrieval_experiments import DOC_MAPPINGS, get_raw_path
    from src.ingestion.reconstructor import StructuralReconstructor
    from src.retrieval.chunking import SectionAwareChunker
    chunks = []
    for doc_id, name in DOC_MAPPINGS.items():
        doc = StructuralReconstructor().reconstruct_document(get_raw_path(name), doc_id)
        chunks.extend(SectionAwareChunker().chunk(doc))
    return chunks


def score_benchmark(chunks, stem_words: bool, scoped_idf: bool, drop_names="off"):
    from experiments.evaluation.benchmark_dataset import get_evaluation_dataset
    from src.retrieval.evaluation import evaluate_retrieval_strategy
    out = {}
    for label, r in retrievers(chunks, stem_words, scoped_idf, drop_names).items():
        s = evaluate_retrieval_strategy(label, r.retrieve, get_evaluation_dataset(), top_k=10, filter_by_target_docs=True)
        out[label] = {"recall@1": round(s.recall_at_1, 3), "recall@5": round(s.recall_at_5, 3),
                      "recall@10": round(s.recall_at_10, 3), "mrr": round(s.mrr, 3), "questions": s.answerable_count}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=102)
    ap.add_argument("--settings", default="plain,stem,stem+scoped,stem+scoped+names",
                    help="comma list of: plain, stem, stem+scoped, stem+scoped+names, stem+scoped+dense_names")
    ap.add_argument("--dense", default="lsa", help='"lsa" or "local:<engine>:<model id>", e.g. local:fastembed:BAAI/bge-small-en-v1.5')
    ap.add_argument("--out", default=str(ROOT / "experiments" / "evaluation" / "retrieval_results.json"))
    args = ap.parse_args()
    global DENSE
    DENSE = args.dense
    t0 = time.time()
    contracts = load_questions(args.limit)
    chunks = build_chunks(contracts)
    bench = benchmark_chunks()
    result = {"dataset": f"CUAD v1 test, {len(contracts)} contracts, {len(chunks)} chunks",
              "cuad": {}, "cuad_named": {}, "benchmark_40": {}}
    wanted = set(args.settings.split(","))
    for tag, stem_words, scoped, names in (("plain", False, False, False), ("stem", True, False, False),
                                           ("stem+scoped", True, True, False), ("stem+scoped+names", True, True, True),
                                           ("stem+scoped+dense_names", True, True, "dense")):
        if tag not in wanted:
            continue
        for label, r in retrievers(chunks, stem_words, scoped, names).items():
            result["cuad"][f"{label}/{tag}"] = score_cuad(contracts, r)
            result["cuad_named"][f"{label}/{tag}"] = score_cuad(contracts, r, named=True)
        for label, v in score_benchmark(bench, stem_words, scoped, names).items():
            result["benchmark_40"][f"{label}/{tag}"] = v
    result["seconds"] = round(time.time() - t0, 1)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    for setname in ("cuad", "cuad_named", "benchmark_40"):
        for key, v in result[setname].items():
            print(f"{setname:13} {key:24} " + "  ".join(f"{m} {v[m]}" for m in ("recall@1", "recall@5", "recall@10", "mrr")))
    print("seconds", result["seconds"])


if __name__ == "__main__":
    main()
