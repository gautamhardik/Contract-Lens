"""Choose the dense weight of the keyword + LSA fusion.

The weight is picked on CUAD *training* contracts and then reported on the test
contracts and the bundled 40-question benchmark, which play no part in the choice.

    python scripts/tune_fusion.py [--train 100] [--out experiments/evaluation/fusion_weight.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.eval_retrieval import (benchmark_chunks, build_chunks, load_questions, retrievers,  # noqa: E402
                                    score_cuad)

WEIGHTS = (0.0, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0)
KEEP = ("recall@1", "recall@5", "recall@10", "mrr", "questions")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=int, default=100)
    ap.add_argument("--out", default=str(ROOT / "experiments/evaluation/fusion_weight.json"))
    args = ap.parse_args()
    from experiments.evaluation.benchmark_dataset import get_evaluation_dataset
    from src.retrieval.evaluation import evaluate_retrieval_strategy

    result = {}
    for split, n in (("train", args.train), ("test", 102)):
        contracts = load_questions(n, split)
        hybrid = retrievers(build_chunks(contracts), True, True)["hybrid_lsa"]
        for named in (False, True):
            for w in WEIGHTS:
                hybrid.dense_weight = w
                v = score_cuad(contracts, hybrid, named=named)
                key = f"{split}{'_named' if named else ''}"
                result.setdefault(key, {})[str(w)] = {k: v[k] for k in KEEP}
                print(key, w, result[key][str(w)], flush=True)
    hybrid = retrievers(benchmark_chunks(), True, True)["hybrid_lsa"]
    for w in WEIGHTS:
        hybrid.dense_weight = w
        s = evaluate_retrieval_strategy("h", hybrid.retrieve, get_evaluation_dataset(), top_k=10, filter_by_target_docs=True)
        result.setdefault("benchmark_40", {})[str(w)] = {
            "recall@1": round(s.recall_at_1, 3), "recall@5": round(s.recall_at_5, 3),
            "recall@10": round(s.recall_at_10, 3), "mrr": round(s.mrr, 3), "questions": s.answerable_count}
        print("benchmark_40", w, result["benchmark_40"][str(w)], flush=True)
    result["chosen_on_train"] = max(WEIGHTS, key=lambda w: result["train"][str(w)]["mrr"] + result["train_named"][str(w)]["mrr"])
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("chosen on train:", result["chosen_on_train"])


if __name__ == "__main__":
    main()
