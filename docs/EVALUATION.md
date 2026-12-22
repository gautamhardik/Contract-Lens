# Evaluation

How the app is tested, what the numbers mean and where they are weak. For the overview see the [README](../README.md).

## Release gate

`scripts/evaluate.py` sends the 40-question gold set (`experiments/evaluation/benchmark_dataset.py`) and the 60-question adversarial set through the real API and checks answers against the expected answers. CI runs it as a release gate (`.github/workflows/ci.yml`): ≥85 % correct, 100 % refusals on unanswerable questions, no wrong answer labelled `supported`. The gate runs on `main` when the `NVIDIA_API_KEY` repository secret is set; without it the job is skipped with a notice.

Limits of this gate: the questions were written by the same author on the same 18 contracts the extraction rules were developed on, an answer counts as correct at ≥60 % token overlap with the expected answer, and a refusal is recognised by phrase lists. No `evaluate.py` result is committed.

**Extraction on unseen contracts (CUAD).** `scripts/eval_cuad.py` prints the 102 contracts of CUAD v1's test split ([Atticus Project](https://www.atticusprojectai.org/cuad), CC BY 4.0, labelled by lawyers) to PDF, runs the app's own parsing and extraction, and scores against the labels. Rules were adjusted using CUAD's separate training contracts only. Result (`experiments/evaluation/cuad_results.json`):

| Field | Precision | Recall | Recall before 2026-12-22 |
|---|---:|---:|---:|
| Governing law | 0.97 | 0.82 | 0.82 |
| Effective date | 0.84 | 0.78 | 0.73 |
| Parties (at least one named correctly) | 0.96 | 0.85 | 0.76 |
| Renewal clause detected | 0.81 | 0.81 | 0.58 |
| Calendar end date | 0.91 | 0.48 | 0.38 |
| Termination without cause detected | 0.91 | 0.69 | 0.24 |

The newer rules were written on training contracts, but a few wrong matches seen on the test contracts (open-ended terms read as renewals, exits that need both parties' agreement) were then fixed, so the renewal and termination scores are not fully independent. Precision on renewal fell from 0.94: several of the extra matches are options to extend that the labels leave out.

Read it as: when a field is filled in it is usually right; many contracts leave it empty.

**Chat answers on unseen contracts (CUAD).** `scripts/eval_answers_cuad.py` loads sampled CUAD test contracts as the only corpus, asks ordinary questions through `POST /api/query` with the contract selected (governing law, dates, term, renewal, termination for convenience, assignment, liability cap, non-compete, exclusivity, audit, insurance, minimum commitment, warranty), and also asks about clauses the lawyers found absent. A model from a different family (Qwen 4 35B) grades each answer against the labelled clause and records a reason. Each set uses different contracts; bugs found on one set were fixed before the next (`experiments/evaluation/answer_accuracy_cuad_set*.json`, 2026-12-22):

| | Set 1 | Set 2 | Set 3 | Set 4 |
|---|---:|---:|---:|---:|
| Questions (contracts) | 49 (25) | 46 (25) | 50 (25) | 31 (17) |
| Correct | 77.6 % | 76.1 % | 80.0 % | 87.1 % |
| Partly correct | 4.1 % | 4.3 % | 2.0 % | 0 % |
| Wrong | 4.1 % | 6.5 % | 8.0 % | 6.5 % |
| Declined | 14.3 % | 13.0 % | 10.0 % | 6.5 % |
| Declined although the clause exists | 5 of 36 | 5 of 33 | 5 of 37 | 2 of 22 |
| Clause absent: correct | 11 of 13 | 12 of 13 | 13 of 13 | 9 of 9 |
| Marked verified: correct | 19 of 20 | 18 of 19 | 24 of 26 | 16 of 18 |

**After the speed and accuracy changes of 2026-12-22** (no hidden model reasoning, a second search before "not found", better search weights, checker fixes), the same questions were asked again (`answer_accuracy_cuad_set*_final.json`):

| 127 questions, sets 2-4 | Before | After |
|---|---:|---:|
| Correct | 104 (82 %) | 115 (91 %) |
| Partly correct | 1 | 6 |
| Wrong | 9 | 5 |
| Declined | 13 | 1 |
| Marked verified: correct | 59 of 63 | 64 of 71 |
| Median time per set | 26-27 s | 7-10 s |

**After writing each fact once** (claims read from the cited sentences instead of a second list), old and new code were asked the 127 questions at the same time (`answer_accuracy_cuad_set*_speed_before.json`, `*_speed.json`): median 6.0 s to 3.6 s, slowest tenth 16.0 s to 11.1 s, correct 113 to 116 (within noise), wrong 5 both times, declined 1 to 2.

**After adding the correction step and the agreement dates**, the 29 affected questions were asked again (`answer_accuracy_cuad_set*_repair.json`): 119 of 127 correct, 6 partly, 2 wrong, none declined; marked verified: 70 of 75 correct. The fixes were designed on these failures, so this shows they work, not how the app does on new contracts.

**After looking up each item on its own, the 127 questions were asked once more** (2026-12-23, `answer_accuracy_cuad_recheck.json`): 118 correct, 6 partly, 3 wrong, none declined; marked verified: 72 of 76 correct, 3 partly, 1 wrong; median 3.7 s, slowest tenth 9.2 s, longest 14.8 s. 70 answers were graded by the model and 57 read by hand, because the grader had become slow. This run found one wrong answer caused by the item search (words describing a contract were read as a list of requests). It was fixed, asked again twice, and is counted with its fixed answer. The difference from 119 is within the variation between runs.

Read these as before/after comparisons, not fresh tests: these questions had helped find earlier bugs, and set 4 alone did not improve (27 of 31 both times).

The table above it shows each set when first asked. Set 2 follows the first routing and checker fixes; set 3 adds the prompt and search-depth changes; set 4 adds further checker fixes. The trend is encouraging but not proven: the sets are small (one rate is roughly ±12 points), and the free model varies between runs. Re-asking set 2 after the prompt and search changes gave 80.4 % correct with the same 13.0 % declined, with three answers moving each way between correct and declined. No clause was invented for the 48 questions about absent clauses. The reverse error does happen: the system sometimes says no such provision appears in the searched sections when one exists. One grader model, rulings saved but not all checked by hand; some CUAD labels are debatable (two set 4 "wrong" dates are contracts that state two dates).

**Long answers (summaries, tables, comparisons).** `scripts/eval_long_answers.py` asks for them on CUAD *training* contracts that no answer test had used, and checks each item against the lawyers' labels and each statement against the full contract. First run, 12 contracts, 30 answers (`experiments/evaluation/long_answer_accuracy.json`; every "wrong" ruling read by hand):

| Answer | Items checked | Correct | Partly | Wrong | Not mentioned | No label to check by |
|---|---|---|---|---|---|---|
| Table | 96 | 78 | 8 | 3 | 0 | 7 |
| Comparison of two contracts | 72 | 60 | 3 | 5 | 0 | 4 |
| Summary (items not asked for by name) | 42 | 34 | 5 | 0 | 3 | 0 |

All 8 wrong items are "not stated" about a term the contract does state. `--coverage` (no model call, 48 contracts) shows the main cause: 245 of 251 labelled clauses reach the model for a table, 140 of 158 for a comparison. The sample is small and one model graded it.

**After looking up each item on its own** (`src/retrieval/clause_finder.py`, `src/rag/items.py`), 251 of 251 and 156 of 158 clauses reach the model, and each "not stated" is checked before it is shown. On 12 further contracts, the same 18 tables and comparisons with the item search off and on: 124 → 139 of 168 items correct, false "not stated" 7 → 1, hidden answers 1 → 0 (`long_answer_new_before.json`, `long_answer_new_after.json`). The "off" run also predates three checker fixes made along the way. Only 7 of the 18 answers earn the "Checked" label; most of the others are partly checked.

The numbers in `experiments/*/README.md` and `docs/internal/agent-context/STATUS.md` are not evidence of accuracy: several were produced with a scripted mock LLM, with retrieval restricted to the correct document, or with metrics that are 100 % by construction. See `docs/internal/AUDIT_FINDINGS.md` §1.4.
