# Project Chronicle — ContractLens

> **Last updated:** 2026-12-23 · **Status:** IN-PROGRESS (everything merged to `main` 2026-12-23; live on Vercel) · **Headline result:** 642 backend tests pass, 17 frontend tests; chat answers on CUAD contracts 76–87 % correct when first asked, 94 % (119/127) after later fixes (§6 E-04 to E-10; known questions, not a fresh test), median answer 3.6 s; extraction governing law P 0.97 / R 0.82 (§6 E-01); independent audit verdict "production-grade for a portfolio" after fixes; findings in [`docs/internal/AUDIT_FINDINGS.md`](internal/AUDIT_FINDINGS.md)
> **Full history:** [`docs/chronicle_archive/`](chronicle_archive/)

**How to read this file.** Sections 0–2 tell you where things stand right now. Sections 3–7 describe the system, its inputs, outputs and results. Sections 8–11 are the lessons. Section 13 is the session log.

---

## 0. Briefing (read this first)
- **Task:** ContractLens is a contract Q&A and analysis app. You ask questions about business contracts (PDFs) and get answers that cite the clause and page. It also extracts obligations, deadlines, amendments and risk signals.
- **Where we are (2026-12-21):**
  - Audit 2026-12-17 (`docs/internal/AUDIT_FINDINGS.md`); Phases A/B and the Vercel + Neon storage design committed on `phase-a-safety` (PR #1, now in `main`).
  - On branch `ui-redesign` (pushed 2026-12-22): the full UI redesign, then backend hardening — LLM resilience (deadline, Retry-After, jitter, circuit breaker), a meaning check of answers (LLM judge), public-demo limits (question quotas, concurrency cap, cancellation), honest load/outage states, extractor improvements measured on CUAD, repo hygiene (LICENSE, `Data/SOURCES.md`, no local paths, internal docs in `docs/internal/`).
  - An independent read-only audit, then a re-audit after fixes: "production-grade for a portfolio" (§13 S-2026-12-21f).
  - 642 backend + 17 frontend tests pass; pip-audit and npm audit clean.
- **What the system is:**
  - Our own code: a FastAPI backend with rule/regex extractors, a BM25 + dense hybrid retriever, a tool-calling agent, an LLM answer step with deterministic claim checks plus an LLM meaning check, and a React/Vite frontend with a three.js landing scene.
  - Borrowed: PyMuPDF, rank-bm25, scikit-learn (LSA), NVIDIA NIM (LLM and embeddings), FlashRank (optional reranker), three / @react-three/fiber / motion / lenis; CUAD v1 (Atticus Project, CC BY 4.0) for evaluation only.
- **Main strategic fact:** extraction was first tuned to the 18 bundled PDFs. On unseen CUAD contracts, extracted values are usually right (precision 0.81–0.97) and more often found than before (recall 0.48–0.85, §6 E-07). Chat answers: 118 of 127 correct, 6 partly, 3 wrong, none declined on known CUAD questions (§6 E-16); tables and comparisons on new contracts: 139 of 168 asked items correct (E-15); on first asking, sets were 76–87 % correct (E-04, E-05).
- **Backup chat provider (2026-12-21):** OpenRouter (key in git-ignored `.env` as `OPENROUTER_API_KEY`) answers when NVIDIA's chat fails; free tier 50 requests/day, so it covers outages only. It cannot help embeddings: its free embedding model runs on the same NVIDIA backend and timed out.
- **Live dependency issue (2026-12-21):** NVIDIA's embedding model answered "DEGRADED function cannot be invoked" (HTTP 400); retrieval runs on BM25 + LSA and retries every 10 min. The local embedding cache had been filled with zero vectors by this outage; it was purged (backup in the session scratchpad).
- **Live site:** https://contract-lens-gamma.vercel.app (S-2026-12-23c). Pushes to `main` deploy by themselves.
- **Rules you must not break:** see §8.

## 1. Project Overview
| Item | Value |
| :--- | :--- |
| Goal | Grounded contract Q&A with page-level citations, plus obligations, amendments, risk and portfolio views |
| Repo | https://github.com/gautamhardik/Contract-Lens (local clone: this folder) |
| Success metric | Defined in README as the `scripts/evaluate.py` gate (≥85 % correct, 100 % refusals). No result file is committed, so it is [UNVERIFIED]. |
| Constraints | Free services only, non-commercial portfolio (owner, 2026-12-18): Vercel Hobby, Neon free, Vercel Blob, NVIDIA free API, OCR.space free key. The corpus lives on local disk, or in Postgres + Blob when `DATABASE_URL` is set; each process holds an in-memory index snapshot. NVIDIA is optional (offline extractive mode without it). |

## 2. Current State & Next Steps
**Live / pending:** all work up to 2026-12-23 is on `main` (merged from `ui-redesign`, which included `phase-a-safety`). Deployed to https://contract-lens-gamma.vercel.app with Neon, Blob and the 18 sample contracts and the AI keys; tested 2026-12-23 (S-2026-12-23c). Local dev servers (API :8000, web :5173) are running at the user's request. All local issues listed on 2026-12-22 were worked through (S-2026-12-22f); the launch video is made (S-2026-12-22l); next are the app upgrades listed below.
**Prioritised queue:**
1. Done 2026-12-23: `ui-redesign` merged into `main` by fast-forward (90a1422 to dee768d, CI green); it included all of PR #1.
2. Done 2026-12-23: deployed on Vercel (S-2026-12-23c). Function 44 MB packed; first request after a quiet period 8–12 s. Still to try: an upload with the admin key.
3. **[P1]** From the demo recording (S-2026-12-22l): "Open in document" marks only the first paragraph of a passage. The kept-topic bug and the waits were worked on in S-2026-12-22m.
4. **[P1]** Answer quality after the decline fixes (§6 E-05): "no such provision" said where one exists (3 of 4 wrong answers in set 3), and contracts that state two dates. Unused CUAD test contracts are exhausted; new contracts are needed for the next fair test.
   - Long answers (§6 E-12, E-13): tables and comparisons say "not stated" about stated terms, mostly because the clause never reaches the model. Fixed in S-2026-12-22p (E-14, E-15).
5. **[P1]** Extraction recall: calendar end date (0.48) is the weakest field (§6 E-07).
6. **[P2]** Split `src/api/server.py` (~1,200 lines) into routers / state / SSE modules (audit item, not done).
7. **[P2]** Rotate the NVIDIA and OpenRouter keys that were pasted in chat; add one as a GitHub secret so the CI answer gate runs.

**Decided 2026-12-22:** record the demo with the current app first; upgrades come after. First candidate: a BERT-type extractive model trained on CUAD to highlight the exact sentence for simple facts (no daily limit), and as the fallback when the free model quota runs out. To measure: accuracy on contracts outside its training split, speed on CPU, package size against Vercel's 500 MB limit. Not tested yet.

**LLM upgrade (user: must stay completely free). Step 1 done 2026-12-22 (S-2026-12-22m); steps 2 and 3 proposed, not approved:** (1) stream the text while the check runs, stop writing the answer twice (text plus claims), short answers without hidden reasoning, fix the kept-topic bug; (2) a second free provider for the check; (3) small local models for simple facts and for the check. Measured on two demo answers (`../demo-workspace/cache/answers.json`): search about 0.02 s, writing 14.3 and 15.2 s, checking and the rest about 5.0 and 8.5 s, of 19.3 and 23.7 s total. Free limits found by web search, not checked on official consoles [UNVERIFIED]: Groq about 100 requests/day since mid-December 2026; OpenRouter 50/day; Mistral's free plan may train on requests; Cerebras has no lasting free tier.

**Decided 2026-12-21:** no scaling work; target is a small demo corpus (tens of contracts).

**Open decisions for the user:**
- Phase C hosting is decided (2026-12-18): Vercel Hobby, non-commercial use confirmed; Neon for the database; free services only. pgvector is not used: at this corpus size the vectors are kept in Postgres and searched in memory.
- CUAD downloaded with the user's approval (2026-12-21) to git-ignored `Data/external/cuad/`.
- Whether to keep the bundled third-party PDFs and the committed model cache in git, and which LICENSE to use.

## 3. Methodology — How the System Works Now
| Stage | What it does | Origin | File |
| :--- | :--- | :--- | :--- |
| PDF reconstruction | Blocks, bboxes, headings, noise tags | ours on PyMuPDF | `src/ingestion/reconstructor.py` |
| Intelligence extraction | Parties, dates, payment, governing law, termination (regex) | ours | `src/ingestion/extractor.py` |
| Obligations / temporal | Modal-verb sentences → obligations, deadlines | ours | `src/ingestion/obligation_extractor.py`, `src/temporal/` |
| Retrieval | Section-aware chunks, BM25 + LSA or NVIDIA embeddings, RRF fusion | ours on rank-bm25, sklearn | `src/retrieval/` |
| Agent | Rule router + optional LLM planner → tools → evidence | ours | `src/agent/` |
| Answer + verify | LLM answer with `[E#]` ids, streamed as an unchecked draft; claims read from the cited sentences, then surface checks and an LLM meaning check | ours | `src/rag/` |
| API | FastAPI, API-key roles, rate limit, SSE | ours | `src/api/` |
| UI | React/Vite single page: landing page with a three.js scene, then a workspace (chat, documents, portfolio) | ours on three, @react-three/fiber, motion, lenis | `frontend/` |

## 4. Inputs
| Input | Location | Size | Notes |
| :--- | :--- | :--- | :--- |
| Sample contracts | `Data/raw/*.pdf` | 18 PDFs, 696 pages (`Data/corpus_manifest.json`) | SEC EDGAR exhibits [source per file UNVERIFIED]. They contain business contact emails and phone numbers. No provenance file. |
| Reranker model | `experiments/reranking/.cache/` | 4.4 MB ONNX + `__MACOSX` junk | Committed to git |

## 5. Outputs & Artifacts
| Artifact | Location | Status |
| :--- | :--- | :--- |
| Audit findings | `docs/internal/AUDIT_FINDINGS.md` | Written 2026-12-17 (moved 2026-12-21) |
| Parse cache | `Data/cache/` (gitignored) | Built locally, 18 docs in 301.6 s |

## 6. Results Ledger
| ID | Date | What changed | Result | Δ vs best | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| A-04 | 2026-12-19 | Vercel/Neon storage redesign (same branch) | pytest 326 passed, 4 skipped (48 s, warm cache); `test_postgres_store.py` 4 passed on PGlite; seed 18 docs in 2 s, cold first request 4.3 s; OCR.space live call returned exact text; pip-audit clean; vitest 7, build OK | +9 tests (4 run only with Postgres) | Pending review |
| A-03 | 2026-12-18 | Phase B fixes (same branch) | pytest 321 passed (490 s); vitest 7 passed; live check confirmed the XSS fix and the delete purge | +51 tests | Pending review |
| E-03 | 2026-12-22 | In-app embedding models vs BM25 + LSA, `scripts/eval_retrieval.py --settings stem+scoped --dense local:…` (MRR; CUAD 102 test / CUAD named / benchmark_40) | BM25 0.596 / 0.579 / 0.817; BM25+LSA 0.601 / 0.626 / 0.663; BM25+bge-small-en-v1.5 0.584 / 0.555 / 0.726 (R@5 bench 0.970); BM25+potion-retrieval-32M 0.565 / 0.569 / 0.724 (`experiments/evaluation/retrieval_local_bge_small.json`, `retrieval_local_potion32m.json`, `retrieval_results.json`) | — | Local model kept opt-in (`CONTRACTLENS_DENSE=local`); default unchanged. Differences of ~0.02 are within noise for ~100 questions [UNVERIFIED significance] |
| E-12 | 2026-12-22 | Long answers, first test: `scripts/eval_long_answers.py`, 12 unused CUAD training contracts, 30 answers (12 summaries, 12 tables, 6 comparisons), grader qwen4-35b, all "wrong" rulings read by hand | Asked items (tables + comparisons, 168): 138 correct, 11 partly, 8 wrong, 11 without a label (two rulings corrected 2026-12-23). Tables 78/96 correct, 3 wrong; comparisons 60/72, 5 wrong. Summaries 34/42 facts correct, 5 partly, 3 not mentioned. 6 of 30 marked verified. Median 27.2 s with 4 questions at once (`experiments/evaluation/long_answer_accuracy.json`) | — | All 8 wrong items say "not stated" about a stated term. Small sample |
| E-16 | 2026-12-23 | All 127 short questions (sets 2-4) asked again after the checker and item-search changes | 118 correct, 6 partly, 3 wrong, 0 withheld (E-10: 119 / 6 / 2); verified 76; median 3.7 s, p90 9.2, max 14.8 (`answer_accuracy_cuad_recheck.json`) | — | 70 graded by qwen4-35b, 57 read by hand because the grader took about 2 minutes per answer. 097 counted after its fix |
| E-15 | 2026-12-23 | Tables and comparisons after the item search, 18 questions per set, grader qwen4-35b. New set: 12 contracts not asked before (`--offset 48`), before = `CONTRACTLENS_ITEM_SEARCH=off` | New set: correct 124 -> 139 of 168, false "not stated" 7 -> 1, withheld 1 -> 0, verified 5 -> 7 of 18. First 12 contracts (known): correct 138 -> 144, false "not stated" 8 -> 1 (`long_answer_new_before.json`, `long_answer_new_after.json`, `long_answer_first12_after.json`) | — | "Before" lacks the three checker fixes too, so the gain is for the whole step. Wrong rulings on labelled items read by hand; the rest not all read |
| E-14 | 2026-12-22 | Same coverage check after the item search (S-2026-12-22p), 48 contracts | Tables 245 -> 251 of 251, comparisons 140 -> 156 of 158 (command output). Clause finder alone, 86 contracts not used to tune it: governing law 72/75, term 71/77, assignment 48/56, termination without cause 25/30, renewal 27/32, liability 23/33 | — | The 48 contracts were used while tuning; the 86 were not |
| E-13 | 2026-12-22 | Do the asked clauses reach the model? `eval_long_answers.py --coverage`, 48 contracts, no model call | Tables 245/251, comparisons 140/158 (command output) | — | 5 of the 8 wrong items in E-12 are clauses that were not given; 3 were given and missed |
| E-10 | 2026-12-22 | Correction step and agreement dates (S-2026-12-22n): the 29 affected questions of sets 2-4 asked again (all date questions and the 3 withheld answers), the other 98 results kept from E-09 | Correct 116 -> 119, partly 4 -> 6, wrong 5 -> 2, declined 2 -> 0; verified and correct 65/71 -> 70/75; verified but wrong 3 -> 1; withheld 3 -> 0; median 3.6 s both (`experiments/evaluation/answer_accuracy_cuad_set{2,3,4}_repair.json`) | — | Fixes were designed on these failures: a repair check, not a fresh test |
| E-11 | 2026-12-22 | Extraction, `scripts/eval_cuad.py --limit 102`, `ed9c377` vs split-ordinal fix | Effective date P 0.845 -> 0.800, R 0.779 both; other fields unchanged; governing law now P 0.96 / R 0.89 (raised by `ed9c377`, E-07 is older) (`cuad_results_repair.json`) | — | The 5 changed values read by hand are the contracts' own dates ("made as of the 16t h day of May, 2017"); CUAD lists four as agreement date only, so the drop is a labelling effect |
| E-09 | 2026-12-22 | Speed fixes (S-2026-12-22m): the same 127 CUAD questions asked of the old (`ed9c377`) and new code at the same time | Old -> new: median 6.0 -> 3.6 s, mean 8.3 -> 5.4 s, p90 16.0 -> 11.1 s, max 54.9 -> 30.5 s, faster on 103 of 127; correct 113 -> 116, partly 8 -> 4, wrong 5 -> 5, declined 1 -> 2; verified and correct 64/72 -> 65/71 (`experiments/evaluation/answer_accuracy_cuad_set{2,3,4}_speed_before.json`, `_speed.json`) | — | Shipped (uncommitted). Accuracy difference is within noise; known questions, not a fresh test. Asked without streaming, before the "that were searched" and time-limit fixes |
| E-06 | 2026-12-22 | Same 127 CUAD questions (sets 2-4) after S-2026-12-22f | Correct 104 -> 115 (82 -> 91 %), partly 1 -> 6, wrong 9 -> 5, declined 13 -> 1; verified and correct 59/63 -> 64/71; median 26-27 s -> 7-10 s (`experiments/evaluation/answer_accuracy_cuad_set{2,3,4}_final.json`) | — | Before/after on known questions, not a fresh test; set 4 unchanged at 27/31 |
| E-07 | 2026-12-22 | Extraction, `scripts/eval_cuad.py --limit 102` (P / R) | Effective date 0.85/0.78, end date 0.91/0.48, governing law 0.97/0.82, parties 0.96/0.85, renewal 0.81/0.81, termination without cause 0.91/0.69 (`cuad_results.json`) | — | Renewal and termination rules corrected after seeing test errors: not fully independent |
| E-08 | 2026-12-22 | LSA weight in fusion, `scripts/tune_fusion.py` (MRR at 1.0 / 0.3) | Train 0.481/0.493, train named 0.515/0.517, test 0.601/0.605, test named 0.626/0.612, bundled 0.663/0.790 (`fusion_weight.json`) | — | 0.3 shipped; train ties 0.3 and 0.5, bundled set broke the tie |
| E-05 | 2026-12-22 | Same evaluation after the decline fixes (S-2026-12-22e) | Set 3 (50 q): correct 80.0 %, wrong 8.0 %, declined 10.0 %. Set 4 (31 q, + checker fixes): 87.1 / 6.5 / 6.5 %. Set 2 re-run: 80.4 / 6.5 / 13.0 % (`experiments/evaluation/answer_accuracy_cuad_set3.json`, `_set4.json`, `_set2_after.json`) | — | Shipped (uncommitted); improvement within noise for these sample sizes |
| E-04 | 2026-12-22 | Chat answers on unseen CUAD contracts, `scripts/eval_answers_cuad.py` (graded by qwen4-35b vs labelled clauses) | Set 1 (49 q, before fixes): correct 77.6 %, wrong 4.1 %, declined 14.3 %. Set 2 (46 q, 25 other contracts, after fixes): correct 76.1 %, wrong 6.5 %, declined 13.0 %; absent-clause questions 0 wrong in 26; answers marked verified correct 37/39 (`experiments/evaluation/answer_accuracy_cuad_set1.json`, `_set2.json`) | — | First measurement of answer accuracy off the tuning corpus; ±~8 pts per rate (n≈100) |
| M-01 | 2026-12-22 | Chat-model benchmark on the app's own prompts (3 verified questions: Spare Backup notice = 60 days, Foxconn law = California, VIAC assignment = refuse; answer + meaning check, 1 try, 90 s) | NVIDIA free API: Nemotron 3.5 Super 3/3 (answers 5–68 s, judge 1–3 s); Qwen4 35B 3/3 (16–81 s, judge 10–21 s); Kimi k3.1, MiniMax m3.1, GLM 5.3 flash, StepFun 5, Inkling 2 timed out (90 s) or invalid request; Nemotron Ultra, Gemma 3 404 for this key. OpenRouter free: GLM 5.3 / Gemma 4 upstream-rate-limited (429), GLM needs reasoning on; Nemotron Super / Lightning free answered in 0.7–1.2 s. Embeddings: all 7 NVIDIA models 400 DEGRADED or 404 for account (command output) | — | Kept Nemotron Super on NVIDIA; OpenRouter backup with in-request fallbacks (Nemotron Lightning, Gemma 4 31B/26B) |
| F-01 | 2026-12-22 | Answer formats (20 + language), follow-ups, prompt style rules, renderer | Live (`/api/query`): abstract table (81 s), legal memo correct on Spare Backup (71 s), timeline with sections (59 s), Q&A on VIAC NDA (63 s), "make that a table" follow-up with sections 9.1(1)–(3) (51 s): all supported, meaning checked. Before the fixes: memo wrong, follow-up withheld, timeline/Q&A falsely "contradicted", 162 s fallback (S-2026-12-22b) | — | Shipped (uncommitted) |
| R-02 | 2026-12-22 | Scoped IDF in BM25 (`CONTRACTLENS_BM25_SCOPED_IDF`, on); optional dropping of the scoped contract's own name from the query (`CONTRACTLENS_SCOPED_QUERY_NAMES`, off); CUAD test PDFs now named after their first party; "named" CUAD queries ("In the agreement with <party>, ...") | Hybrid BM25+LSA, recall@5 (MRR): CUAD named 0.799 (0.603) → scoped 0.823 (0.626) → +names 0.795 (0.596); CUAD plain 0.800 (0.603) → 0.792 (0.601) → 0.792 (0.601); 40-q benchmark 0.818 (0.615) → 0.879 (0.663) → 0.849 (0.658). (`experiments/evaluation/retrieval_results.json`, 1,462 s, run under heavy CPU load from other programs) | scoped: +2.4 / +6.1 points on named / benchmark, −0.8 on plain; names: −2.8 / −3.0 | Scoped IDF kept on; name dropping kept off (net loss although it fixed the Spare Backup case) |
| R-01 | 2026-12-21 | BM25 light stemming (`src/retrieval/lexical.py`, `CONTRACTLENS_BM25_STEM`, default on), `scripts/eval_retrieval.py` | CUAD test (102 contracts, 1,185 labelled clause questions, CUAD's own descriptions as queries; hit = labelled span in a top-k chunk): hybrid BM25+LSA R@5 0.786 → 0.800, MRR 0.587 → 0.603; BM25 alone R@5 0.770 → 0.803, MRR 0.570 → 0.609; by clause type 14 up, 8 down (largest: liquidated damages 0.86 → 0.71), 18 same. Bundled 40-q benchmark (33 answerable): BM25 R@5 0.849 → 0.939, MRR 0.729 → 0.790; hybrid R@5 0.788 → 0.818, R@1 0.455 → 0.424 (1 question). (`experiments/evaluation/retrieval_results.json`) | small, consistent gain | Kept on; live: "What law governs the Foxconn agreement?" now supported, California, p.13 |
| L-02 | 2026-12-21 | OpenRouter backup chat provider (`FailoverLLMProvider`), live check with NVIDIA given an invalid key on purpose | grounded answer by `openrouter:nvidia/nemotron-3.5-super-vl:free` in 6.7 s with citation [E1]; judge call (reasoning off) 1.7 s, verdict supported; key info: free tier, 50 free requests/day; free embedding model `nvidia/nemotron-3.5-embed-1b:free` returned HTTP 504 twice (command output) | new | Backup works for chat; not a fix for the embeddings outage |
| E-01 | 2026-12-21 | CUAD v1 test split (102 unseen contracts), extraction only, `scripts/eval_cuad.py` | governing law P 0.97 R 0.82; effective date P 0.86 R 0.73; parties P 0.92 R 0.76; renewal P 0.94 R 0.58; calendar expiration P 1.00 R 0.38; termination for convenience P 1.00 R 0.24; 0 crashes (`experiments/evaluation/cuad_results.json`) | governing law R +0.22, effective date R +0.29 vs the same rules at HEAD | First measurement on unseen contracts; answer accuracy with the live model still unmeasured |
| U-01 | 2026-12-21 | Frontend redesign (branch `ui-redesign`, uncommitted) | vitest 7 passed; lint exit 0; build OK: main JS 415 kB, lazy 3D chunk 939 kB (command output, S-2026-12-21c) | main JS +94 kB vs A-02 | Awaiting user review |
| A-02 | 2026-12-18 | Phase A fixes (branch `phase-a-safety`) | pytest 270 passed, 0 failed (125 s); pip-audit: no known vulnerabilities; frontend lint 0 errors, build OK (321 kB JS) | +14 tests, −2 failures | Pending review |
| A-01 | 2026-12-17 | Baseline audit run at `90a1422` | pytest 254 passed / 2 failed (FlashRank vs unpinned `tokenizers`); pip-audit: python-multipart 0.0.22, orjson 3.11.9, python-dotenv 1.1.0 vulnerable; npm audit 0; frontend build OK 320 kB JS | — | Baseline |

## 7. Evaluation — What to Trust
- `experiments/rag`: uses `FakeLLMProvider` with canned answers and `filter_doc_ids` set to the gold document. Its numbers are not valid for the system.
- `experiments/adversarial`: "safe" means no citations or a refusal word appears, so the result is 100 % by construction.
- "Holdout" (`experiments/evaluation/holdout_dataset.py`): same author, same 18 documents, 10 questions. It is not independent.
- `src/retrieval/evaluation.py:195`: `unans_safe_rate = 1.0` is hardcoded.
- Retrieval comparison: 33 answerable questions, so one question is about 3 points. BM25 beats Hybrid on R@3 and MRR.
- `scripts/evaluate.py` (the real-API gate) is lenient: a 0.6 token-overlap threshold and refusal phrase lists. No result is committed.

## 8. Rules & Invariants
| # | Rule | Why (evidence) |
| :--- | :--- | :--- |
| 1 | No document-name, party-name or section-number special cases in `src/` | `builder.py:352-358`, `planner.py:95` break on any other corpus |
| 2 | Never render model or contract text as HTML | `ChatView.jsx` XSS |
| 3 | Report metrics only from runs through the real API, on data not used to write the rules | §7 |

## 9. Dead Ends (negative knowledge)
| Approach | Result | Root cause | Rule going forward |
| :--- | :--- | :--- | :--- |
| Word-overlap claim verification (60 % stems) | Accepts party-swapped claims | Overlap ignores subject and polarity | Use entailment (NLI or LLM judge) per answer sentence |

## 10. Lessons (strategic)
- Benchmarks were written by the same author on the same 18 PDFs used to tune the regexes, so the scores are inflated.

## 11. Known Issues & Uncertainties
- The full list of the first audit is in `docs/internal/AUDIT_FINDINGS.md`.
- Final audit of 2026-12-22 (`docs/internal/FINAL_AUDIT_2026-12-22.md`): all 5 high and 18 medium items fixed the same day (S-2026-12-22h). Left as is: `server.py` is one long file; other browsers keep their own saved chat after a contract is removed.
- Correction (2026-12-18): EVALUATION.md's "9 contracts, 353 pages" is right. That chunking experiment used 9 target contracts; the audit agent's earlier claim was wrong.
- STATUS lists Phase 46 "zero hardcoding", which contradicts `builder.py:352-358`.
- NVIDIA model names in `.env.example` were not checked against the live catalogue [UNVERIFIED].

## 12. Environment & How to Run
- Setup (Windows, verified 2026-12-17): `python -m venv .venv`, then `.venv/Scripts/python -m pip install -r requirements-dev.txt`
- Commands:
```
.venv/Scripts/python scripts/build_parse_cache.py   # 301.6 s cold, 18 docs
.venv/Scripts/python -m pytest -q
cd frontend && npm ci && npm run build && npm run lint
```

## 13. Session Log (newest first)
### S-2026-12-23c — Deployed on Vercel and tested (branch `main`)
- **Intent:** user asked to deploy the complete app on Vercel's free plan.
- **Created on Vercel:** project `contract-lens` (team `hahardik`, Node 24.x, production branch `main`, connected to the GitHub repo so pushes deploy by themselves); private Blob store `contract-lens-pdfs` (iad1), connected to production; variables `CONTRACTLENS_ENV`, `CONTRACTLENS_ANON_ROLE=viewer`, `CONTRACTLENS_MAX_UPLOAD_MB=4`, `VITE_MAX_UPLOAD_MB=4`.
- **Result (Vercel build log):** first build ready in 23 s; function 44 MB packed, 300 MB before Vercel's own reduction (limit 500 MB). https://contract-lens-gamma.vercel.app answers 200; `/api/health` says `loading` with 0 documents, because there is no database yet.
- **Problems:** `vercel deploy` from this computer failed while uploading 67 MB ("fetch failed"), so builds come from GitHub. The first GitHub build, of `ui-redesign`, was made the production version. The CLI added `.env*` to `.gitignore`; narrowed to `.vercel` and `.env.local`.
- **Database:** the user accepted Neon's terms; database `contract-lens-db` (plan `free_v3`, iad1, no auth add-on) connected to production. The 18 sample contracts were loaded with `scripts/seed_database.py --no-embed` (the first run hit its time limit after 5; re-running skipped those; 13 took 206 s from this connection). The pulled settings file was deleted afterwards.
- **Live checks (2026-12-23, no AI key yet):** `/api/health` healthy with 18 documents, 8.4 s on a first request and 2.0 s on the next; visitors get the `viewer` role; delete, clear and metrics without a key answer 403; a question gets only quoted passages (0.96 s) and the quotes did not answer it.
- **Keys:** the user added `NVIDIA_API_KEY`, `OPENROUTER_API_KEY` and `CONTRACTLENS_API_KEYS`; redeployed; `/api/health` healthy with no warnings.
- **Live answers (6 questions as a visitor):** first words 1.2–2.2 s and finished in 3.4–10.8 s for the 5 sent by script; 11.0 s for the one asked in the browser. California law (Turtle Beach) and the governing law and 45-day payment term (Sun) checked against the PDFs: right. A made-up clause was declined. The two long answers and the browser one were only "partly checked".
- **Weak answer:** for ending the Sun agreement early, it said the passages found do not state the grounds; clause 27.1 does (30 days to fix a breach). Same missed-passage problem as §2 item 4.
- **Pages:** chat, source panel, "Open in document" (page 13, clause marked), portfolio totals and the 375 px phone width work; no console errors. Upload, delete and clear without a key answer 403.
- **Server log:** 503s only in the first seconds after a start (planned "still starting" reply, the page retries); one 500 on `/api/portfolio` in the first build, before the database existed, cause not found, not seen again.
- **Not tested:** upload with the admin key on the live site; the OpenRouter backup online; use close to the free limits.
- **README:** live link and a note about the first-visit wait added under the badges, pushed to `main` at the user's request.
- **Next:** the user tries an upload with the admin key.

### S-2026-12-23b — Everything committed; new README (branch `ui-redesign`)
- **Intent:** user asked to commit and push all work and to make the README visually strong.
- **Commits:** the work of S-2026-12-22m to S-2026-12-23a with its result files (added with `git add -f`), then the README and its assets.
- **Files:** `~` `README.md` (short, visual); `+` `docs/REFERENCE.md` and `docs/EVALUATION.md` (the technical and evaluation text moved out of the README, plus the 2026-12-23 re-ask); `+` `docs/assets/`: `demo.webp` (15 s screen capture in real time), five screenshots, `hero.svg`, `how-it-works.svg`, `results.svg`, `architecture.svg` (replaced a Mermaid diagram that GitHub showed as "Unable to render rich display" in one capture); `~` `frontend/src/design/workspace.css`.
- **Fixed on the way:** headers of answer tables could not wrap, so a two-contract comparison pushed its last column out of view.
- **How the assets were made:** headless Chrome on the local app with the two demo contracts; SVG text is converted to outlines (Geist and Instrument Serif, both open fonts), so no font is loaded. `results.svg` is drawn from `answer_accuracy_cuad_set2-4.json` (first asked: 102 / 3 / 13 / 9), `answer_accuracy_cuad_recheck.json` and `long_answer_new_after.json`. The generator was a temporary script and is not in the repo: redraw the figure if those numbers change.
- **Checks:** 642 backend and 17 frontend tests passed, lint has warnings only, build passes, README links resolve, rendered with GitHub's markdown API in light and dark. The comparison shown was read against both contracts.
- **Seen, not fixed:** the source panel starts at the beginning of the passage, not at the clause used (already in §2); that comparison took 49 s when first asked.
- **Pushed:** fef2ddf (app work), b24dc5b (README), a6531f9 (`architecture.svg`, titled "From PDF to answer"). The README at a6531f9 was viewed on github.com and every image loads.
- **Merged (user's request):** `main` fast-forwarded from 90a1422 to dee768d after CI passed (`test`, `postgres-store`; the answer-quality gate is skipped without a repository key). No branch was deleted.
- **Next:** deploy (§2).

### S-2026-12-23a — Short questions checked for regressions (branch `ui-redesign`)
- **Intent:** the checker changes of S-2026-12-22p had not been tried on the 127 short questions.
- **Found, caused by S-2026-12-22p:** words that only describe a contract ("its successors and assigns ... either party ... audit") were read as a list of requested items in 3 of 127 questions; 097 Audit Rights was answered wrongly. Fix: `listed_count` in `clause_finder.py`; the item search now needs three items standing together as a list, or a comparison. After it, 0 of the 127 trigger it, 097 is right and verified (asked twice), and coverage is unchanged (251/251 and 156/158).
- **Found, older:** a passage id used as a subject ("[E3] states that") was removed and left broken text; now "The contract states" (`generator.py`).
- **Not caused by code:** 070 Governing Law (names Singapore law first; the contract has three laws by affiliate) and 085 Expiration Date (gives January 20, 2012 but calls it only an amendment date). Their first prompts are byte-identical before and after the changes; the model answers differently between runs. Prompts differ for 9 date questions (intended) and 2 audit questions (cause not looked into).
- **Checks:** 608 earlier tests passed, 4 skipped; `test_item_search.py` + `test_answer_repair.py` 34 passed.
- **Results:** §6 E-16. `answer_accuracy_cuad_recheck.json` also needs `git add -f`.

### S-2026-12-22p — Fix false "not stated" in tables and comparisons (branch `ui-redesign`, uncommitted, finished 2026-12-23)
- **Intent:** act on E-12/E-13: asked clauses did not reach the model, and some were given and missed.
- **Changes:**
  - `+ src/retrieval/clause_finder.py`: finds the clause for each listed item by its usual wording, in the full text of each contract.
  - `+ src/rag/items.py`, `~ src/agent/tools.py`, `prompts.py`: a question with three or more items (or two contracts) gets those clauses in reserved room with a note of which passage may hold which item. Each "not stated" is then checked; a find counts only with a quote that is in the clause, and the answer is rewritten once and checked in full. Off with `CONTRACTLENS_ITEM_SEARCH=off`.
  - `~ src/rag/generator.py`: table rows are checked per contract; section columns, titles such as "Detail" and "not stated" cells are not treated as claims. `~ src/rag/verifier.py`: numbers in a file name are not contract facts; the date rule also covers short table cells.
  - `~ scripts/eval_long_answers.py` (`--kinds`), `.env.example`; `+ tests/test_item_search.py`; one expectation in `tests/test_answer_streaming.py` changed to per-contract claims.
- **Checks:** 608 earlier tests passed, 4 skipped (196 + 227 + 185); `test_item_search.py` and `test_answer_repair.py` 32 passed (command output).
- **Problems:** two patterns with nested repeats ran for minutes (rewritten, speed test added). The prompt re-sorted the reserved clauses after they were numbered, so answers cited the wrong passages and were rejected (order now kept, test added). A first scoring run was made before that fix and is not used. Two older checker faults found on comparisons and fixed: the meaning check cut statements (and questions) at 200 characters and rejected them as truncated (`judge.py`); one sentence about two contracts ("A does not renew, B does") was called a contradiction (`verifier.py`).
- **Results:** §6 E-14, E-15.
- **Left:** one false "not stated" in each set: a "Governing law" section that only names arbitration places (debatable), and "a one year engagement" (contract 395) missed in the comparison though its table has it. An amendment's date is answered with the date of the original agreement (258, 309). 11 of 18 long answers are only partly verified. Tables take longer: 13.5 s against 9.4 s median in the one paired run (made before the last fixes).
- **Live check (demo API restarted):** a comparison of two demo contracts showed its draft after 7.9 s and was checked after 19.8 s; a table 9.5 s and 11.9 s; both partly verified. In `long_answer_first12_after.json` the grader counts 143 correct; one of its "wrong" rulings (395 assignment) is a grader error, hence 144.
- **Follow-up:** the 127 short questions were asked again in S-2026-12-23a.
- **Next:** faster long answers; label more correct long answers as checked.

### S-2026-12-22o — Accuracy test for long answers (branch `ui-redesign`, uncommitted)
- **Intent:** summaries, tables and comparisons had never been scored.
- **Changes:** `+ scripts/eval_long_answers.py` (ask, grade, `--grade-only`, `--coverage`), `+ experiments/evaluation/long_answer_accuracy.json` (git-ignored folder: `git add -f`), `~ README.md`. No product code changed.
- **Results:** §6 E-12, E-13.
- **Reading:** the answers rarely state something false; they leave out stated terms. Real errors besides the 8: a party name misspelled in one summary (171); a wrong termination right in one summary (343). Correction 2026-12-23: this entry first also called "either party may terminate" (343) an error; both parties have that right, the answer was correct. The word check marks most long answers only "partly checked".
- **Problems:** a short network failure during grading lost 12 full-text checks; the grader now waits and they were run again. The grader was wrong in 3 of its 11 "wrong" rulings and lists some correct statements as false, so its raw count of false statements (19) is too high; read the file, not the count.
- **Next (proposed):** search once per requested item and contract, so each asked clause reaches the model; re-check "not stated" cells before showing them. Measure with `--coverage`, then on unused contracts (`--offset 12`).

### S-2026-12-22n — Repair rejected answers, name all agreement dates (branch `ui-redesign`, uncommitted)
- **Intent:** the 11 not fully right answers of E-09 were read by hand; fix the withheld good answers and the two-date mistakes.
- **Correction:** S-2026-12-22m said 094 was withheld rightly. It was not: the answer (May 16, 2017) was correct, the contract prints "16t h day of May".
- **Changes:**
  - `+ src/rag/repair.py`, `~ src/agent/tools.py`, `generator.py`, `prompts.py`, `executor.py`: an answer the checks reject is sent back once with what they found, and the new answer goes through the same checks. If it fails too, it is withheld as before. Only when 30 s are left. Off with `CONTRACTLENS_CORRECT_ANSWERS=off`. `metadata.corrected_after_check` reports it.
  - `+ src/temporal/agreement_dates.py`: finds a contract's own dates (opening, effective-date label, start of the term, signatures). A question about the agreement's date gets all of them when they differ (15 of the 102 CUAD test contracts), and the answer must name each one.
  - `~ src/temporal/dates.py`: split ordinals ("16t h"), and 3/4/11 on signature lines.
  - `~ src/rag/verifier.py`: days and years are compared as dates; a short statement whose complete dates are all in the cited clause and which the meaning check supports counts as supported (it failed a word count before).
  - `+ tests/test_answer_repair.py` (17 tests); `~ README.md`, `.env.example`.
- **Checks:** pytest 625 passed, 4 skipped (command output). No frontend change.
- **Results:** §6 E-10, E-11. No answer got worse in E-10.
- **Left:** 072 (says a non-compete exists; CUAD lists none, debatable), 057 (a minimum of adverts per page missed).
- **Next:** a small accuracy test for summaries, comparisons and tables (never measured); then faster long answers; new contracts for a fresh test.

### S-2026-12-22m — Speed fixes, step 1 of the LLM upgrade (branch `ui-redesign`, uncommitted)
- **Intent:** the owner found answers too slow; make them appear and finish sooner without losing accuracy, on free services only.
- **Changes:**
  - `+ src/rag/draft.py`, `~ src/rag/nvidia_provider.py`, `~ src/api/server.py`: the answer is streamed as `draft` events while it is written, labelled "Draft · not checked yet", then "Checking against the clauses…", then replaced by the checked answer (or withdrawn). Off with `CONTRACTLENS_STREAM_DRAFTS=off`. This reverses the earlier rule that an unchecked draft is never shown.
  - `~ src/rag/prompts.py`, `~ src/rag/generator.py`: the model writes each fact once. Claims are read from the cited sentences, bullets and table rows (`claims_from_answer`) instead of a second list; CSV/JSON and translated answers still list them. An answer that cites nothing is asked again with the list.
  - `~ src/rag/judge.py`: a reason is asked only for statements that fail.
  - `~ src/rag/generator.py` (failover): a stalled NVIDIA call goes to the backup after 12 s without a first word (streams) or 14 s (check) instead of 22 s. Found when one check stalled and an answer took 38.3 s.
  - `~ src/api/server.py`, `~ src/agent/agent.py`: "summary of both docs" is no longer turned into the previous question, and a question about both / all of 2-3 contracts searches each of them (one search returned passages of one contract only; "compare the liability limits in both contracts" returned a table without liability).
  - `~ frontend/src/App.jsx`, `ChatView.jsx`, `sse.js`: drafts, labels, and scrolling that keeps following the text (a smooth scroll in progress used to count as the reader leaving).
  - `~ .env.example`, `~ README.md` (drafts, time limits, what is checked, speed results); `+ tests/test_answer_streaming.py`.
- **Hidden reasoning:** already off since S-2026-12-22f, so that planned item needed no change.
  - `~ src/rag/verifier.py`: "No … provision appears in the sections of this agreement that were searched" is recognised as "not found", like the "contract" wording (one such answer was withheld, one was labelled supported).
- **Checks:** pytest 608 passed, 4 skipped; vitest 17 passed; build OK (command output). In the browser: draft label, checking label, final label and scrolling confirmed.
- **Results:** §6 E-09: median 6.0 -> 3.6 s, accuracy not lower (113 -> 116 of 127). Live on the two demo contracts (single runs): a termination question showed its first words after 0.8 s and was checked after 3.1 s; "summary of both docs" 2.7 s and 27.4 s; a liability comparison 0.7 s and 13.2 s.
- **Withheld answers:** 3 of 127 against 1 before. Asked again with the final code: 056 is now a proper "not found"; 037 (says "no party" where the clause binds Party B only) and 094 (day of the date not in the cited text) are still withheld by the checks.
- **Limits:** long formatted answers still take 13 to 30 s in full; the free NVIDIA service sometimes stalls.
- **Next:** owner tries the app; then commit (the four `long_answer_*.json`, six `*_speed*.json`, three `*_set*_repair.json` and `cuad_results_repair.json` files need `git add -f`: `experiments/` is git-ignored); then a second free provider for the check, or small local models (§2).

### S-2026-12-22l — Launch and demo video (project folder outside the repo)
- **Intent:** cut the user's 7:03 screen recording (`demo.mp4`, 3840x2400, 60 fps) into one launch, advertisement and demo video without showing the taskbar, file dialogs or other PC details.
- **Where:** `../launch-video/` (not in git). `tools/cuts.py` = shot list with source times; `tools/plan.mjs` = the edit, timed from the narration and snapped to the music's beat; `src/` = motion graphics (Remotion 4); `tools/mix.py` = sound mix and subtitles; `tools/render.py` = chunked render; `CREDITS.md` = music, effects, voice and font licences. Reproduce in that order.
- **Edit:** three acts, 3:06 long; waits are sped up 8x with a visible badge that counts to the time the app itself reported (24.0, 15.5, 9.0, 15.1, 19.3, 23.7 s). Added text sits beside the recording; only the magnifier effect goes over it. The file dialog is replaced by a PDF card.
- **Seen in the recording, to fix in the app:** (1) "summary of both docs" was answered with termination rights only: the follow-up kept the previous topic; (2) for the termination answer, "Open in document" marks only the first paragraph of the passage (3.5 Reciprocal Marketing), not the clause used (4. Term and Termination); (3) the upload message shows the stored file name with its hash suffix.
- **Result:** `../contractlens-launch.mp4` (2560x1440, 60 fps, 185.6 s, about 232 MB, H.264/AAC, BT.709) and `../contractlens-launch.srt`. Checks on the finished file: 744 frames sampled at 4 per second, none black, no taskbar or file dialog seen; -16.1 LUFS, peak -1.6 dBFS (ffmpeg ebur128); a speech recogniser read every narration line from the full mix, with one homophone ("Siberian" for "Cyberian").
- **Fixed during review:** the recorder's auto-zoom slides past the screen edge and shows a black strip in three clips (`tools/edges.py` finds them, `EDGE` in `tools/cuts.py` fills them, and also covers compression specks at the left edge of two clips); gradient text turned into a solid block when the theme changed (use `backgroundImage`, not `background`, with clipped text); headlines overlapped the speed badge.
- **Problem:** one render test with three processes left 2 GB of free RAM; the script now runs two with a capped frame cache and waits when memory is low.

### S-2026-12-22k — Parties, date and governing law of one contract
- **Intent:** fix the three misses found in S-2026-12-22j.
- **Causes:** "who are the parties" about one contract was routed to the cross-contract graph lookup, which never reads the text; the party pattern missed "Name (SHORT) A Texas Corporation"; the governing-law pattern required "laws of".
- **Files:** `~` `src/agent/router.py` (`PARTIES_OF_ONE` -> contract details), `src/agent/tools.py` (reads the opening paragraphs when fewer than two parties or no date were extracted), `src/ingestion/extractor.py` (more governing-law wordings, unquoted short names), `src/rag/prompts.py` (asked when signed: give the agreement's date, say no separate signing date is stated), `src/retrieval/clause_terms.py`; `+` `tests/test_parties_of_one_contract.py`.
- **Results (console output):** CUAD test split, 102 contracts; the patterns were adjusted while looking at this split, so it is not a held-out score: governing law correct 68 -> 74 of 83, wrong values 2 -> 3; two or more parties 77 -> 78. The weak field is still parties: 24 contracts give fewer than two, which the opening paragraphs now cover in chat answers but not in the Documents and Portfolio pages.
- **Live check:** 6 questions on 3 contracts answered from the text, including one where the extractor finds no party. pytest 582 passed, 4 skipped.
- **Side effect:** saved answers for the 18 bundled contracts were made with the old code and are not reused; the first ask of each question calls the model again.

### S-2026-12-22j — Empty workspace and test contract for the demo recording
- **Intent:** user wants to start the demo with no contracts loaded and upload live.
- **Setup (outside the repo, in the parent folder):** `demo-workspace/` (empty data folder), `demo-documents/` (two PDFs), local dev-server entry `contractlens-demo-api` (same port 8000, `CONTRACTLENS_DATA_DIR` set to `demo-workspace`). The normal entry `contractlens-api` still loads the 18 contracts. Only one of the two can run at a time.
- **Documents:** CNET – Cyberian Outpost Promotion Agreement (1998), text from CUAD v1 (public SEC filing) typeset into a 7-page PDF with `scripts/eval_cuad.py`; copy of the bundled Sun Microsystems agreement for the comparison question.
- **Results (console output):** upload 0.6–2.9 s; 12 questions on the CNET contract answered in 2–26 s, read against the contract text without finding a wrong answer; removal returns the workspace to 0 contracts.
- **Problems found (fixed in S-2026-12-22k):** on the iMedicor – USA MCO contract (CUAD, not used in the demo) "Who are the parties and when was this agreement signed?" was declined although the parties are stated, and the comparison table said governing law "Not stated" (text: "internal laws State of New York"). For CNET, the "signed" question gives the parties but not the agreement date (January 26, 1998).

- Archived (verbatim) in [`docs/chronicle_archive/2026-12_session_log.md`](chronicle_archive/2026-12_session_log.md): S-2026-12-22i; S-2026-12-22h; S-2026-12-22g; S-2026-12-22f; S-2026-12-22e; S-2026-12-22d; S-2026-12-22c; S-2026-12-22b; S-2026-12-22a; S-2026-12-21i; S-2026-12-21h; S-2026-12-21g; S-2026-12-21f; S-2026-12-21e; S-2026-12-21d; S-2026-12-21c; S-2026-12-21b; S-2026-12-21; S-2026-12-19b; S-2026-12-19; S-2026-12-18d; S-2026-12-18c; S-2026-12-18b; S-2026-12-18; S-2026-12-17

## 14. Glossary
| Term | Meaning |
| :--- | :--- |
| NIM | NVIDIA Inference Microservices (hosted LLM and embedding API) |
| RRF | Reciprocal Rank Fusion of BM25 and dense rankings |
| LSA | Latent Semantic Analysis (TruncatedSVD on TF-IDF), the offline dense retriever |
