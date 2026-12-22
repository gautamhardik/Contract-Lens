# Project Chronicle — ContractLens

> **Last updated:** 2026-12-21 · **Status:** IN-PROGRESS (backend hardening + UI redesign pushed on branch `ui-redesign`, no PR yet; PR #1 for `phase-a-safety` open; not deployed) · **Headline result:** 533 backend tests pass, 16 frontend tests; chat answers on CUAD contracts 76–87 % correct when first asked, 91 % (115/127) after later fixes (§6 E-04 to E-06); extraction governing law P 0.97 / R 0.82 (§6 E-01); independent audit verdict "production-grade for a portfolio" after fixes; findings in [`docs/internal/AUDIT_FINDINGS.md`](internal/AUDIT_FINDINGS.md)
> **Full history:** [`docs/chronicle_archive/`](chronicle_archive/)

**How to read this file.** Sections 0–2 tell you where things stand right now. Sections 3–7 describe the system, its inputs, outputs and results. Sections 8–11 are the lessons. Section 13 is the session log.

---

## 0. Briefing (read this first)
- **Task:** ContractLens is a contract Q&A and analysis app. You ask questions about business contracts (PDFs) and get answers that cite the clause and page. It also extracts obligations, deadlines, amendments and risk signals.
- **Where we are (2026-12-21):**
  - Audit 2026-12-17 (`docs/internal/AUDIT_FINDINGS.md`); Phases A/B and the Vercel + Neon storage design committed on `phase-a-safety` (PR #1, CI green, not merged).
  - On branch `ui-redesign` (pushed 2026-12-22): the full UI redesign, then backend hardening — LLM resilience (deadline, Retry-After, jitter, circuit breaker), a meaning check of answers (LLM judge), public-demo limits (question quotas, concurrency cap, cancellation), honest load/outage states, extractor improvements measured on CUAD, repo hygiene (LICENSE, `Data/SOURCES.md`, no local paths, internal docs in `docs/internal/`).
  - An independent read-only audit, then a re-audit after fixes: "production-grade for a portfolio" (§13 S-2026-12-21f).
  - 533 backend + 16 frontend tests pass; pip-audit and npm audit clean.
- **What the system is:**
  - Our own code: a FastAPI backend with rule/regex extractors, a BM25 + dense hybrid retriever, a tool-calling agent, an LLM answer step with deterministic claim checks plus an LLM meaning check, and a React/Vite frontend with a three.js landing scene.
  - Borrowed: PyMuPDF, rank-bm25, scikit-learn (LSA), NVIDIA NIM (LLM and embeddings), FlashRank (optional reranker), three / @react-three/fiber / motion / lenis; CUAD v1 (Atticus Project, CC BY 4.0) for evaluation only.
- **Main strategic fact:** extraction was first tuned to the 18 bundled PDFs. On unseen CUAD contracts, extracted values are usually right (precision 0.81–0.97) and more often found than before (recall 0.48–0.85, §6 E-07). Chat answers: 115 of 127 correct, 5 wrong, 1 declined on known CUAD questions (§6 E-06); on first asking, sets were 76–87 % correct (E-04, E-05).
- **Backup chat provider (2026-12-21):** OpenRouter (key in git-ignored `.env` as `OPENROUTER_API_KEY`) answers when NVIDIA's chat fails; free tier 50 requests/day, so it covers outages only. It cannot help embeddings: its free embedding model runs on the same NVIDIA backend and timed out.
- **Live dependency issue (2026-12-21):** NVIDIA's embedding model answered "DEGRADED function cannot be invoked" (HTTP 400); retrieval runs on BM25 + LSA and retries every 10 min. The local embedding cache had been filled with zero vectors by this outage; it was purged (backup in the session scratchpad).
- **Next decision (user):** open a PR for `ui-redesign` and merge; then deploy (§2).
- **Rules you must not break:** see §8.

## 1. Project Overview
| Item | Value |
| :--- | :--- |
| Goal | Grounded contract Q&A with page-level citations, plus obligations, amendments, risk and portfolio views |
| Repo | https://github.com/gautamhardik/Contract-Lens (local clone: this folder) |
| Success metric | Defined in README as the `scripts/evaluate.py` gate (≥85 % correct, 100 % refusals). No result file is committed, so it is [UNVERIFIED]. |
| Constraints | Free services only, non-commercial portfolio (owner, 2026-12-18): Vercel Hobby, Neon free, Vercel Blob, NVIDIA free API, OCR.space free key. The corpus lives on local disk, or in Postgres + Blob when `DATABASE_URL` is set; each process holds an in-memory index snapshot. NVIDIA is optional (offline extractive mode without it). |

## 2. Current State & Next Steps
**Live / pending:** branch `ui-redesign` holds the redesign and all backend work of 2026-12-21/22, pushed to GitHub on 2026-12-22 (first commit 82353fa); no PR opened for it. `phase-a-safety` is pushed with PR #1 open. Nothing is deployed. Local dev servers (API :8000, web :5173) are running at the user's request. All local issues listed on 2026-12-22 were worked through (S-2026-12-22f); next is the demo recording.
**Prioritised queue:**
1. **[P0]** User: open a PR for `ui-redesign` (pushed 2026-12-22; decide whether it goes into PR #1 or a second PR); merge.
2. **[P0]** Deploy on Vercel per `docs/DEPLOY_VERCEL.md` (user creates accounts and keys, runs `scripts/seed_database.py`). Measured: function dependencies 366 MB (< 500 MB). Not measured: Vercel build, cold start on Neon, Neon/Blob free limits [UNVERIFIED].
3. **[P1]** Answer quality after the decline fixes (§6 E-05): "no such provision" said where one exists (3 of 4 wrong answers in set 3), and contracts that state two dates. Unused CUAD test contracts are exhausted; new contracts are needed for the next fair test.
4. **[P1]** Extraction recall: calendar end date (0.48) is the weakest field (§6 E-07).
5. **[P2]** Split `src/api/server.py` (~1,200 lines) into routers / state / SSE modules (audit item, not done).
6. **[P2]** Rotate the NVIDIA and OpenRouter keys that was pasted in chat; add it as a GitHub secret so the CI answer gate runs.

**Decided 2026-12-21:** no scaling work; target is a small demo corpus (tens of contracts).

**Open decisions for the user:**
- When to open the `ui-redesign` PR and merge.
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
| Answer + verify | LLM answer with `[E#]` ids, then word-overlap claim check | ours | `src/rag/` |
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
- The full list is in `docs/internal/AUDIT_FINDINGS.md`.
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
### S-2026-12-22f — "Fix everything" (local issues; branch `ui-redesign`, uncommitted)
- **Intent:** user asked to fix every local issue listed (speed, search mix, missed clauses, blank fields, risk flags, untested formats and pages).
- **Speed:** `~` `src/rag/nvidia_provider.py` (no hidden reasoning by default; formats get double tokens at once), `src/rag/judge.py` (the no-reasoning switch was dropped by the fail-over wrapper), `src/rag/generator.py` (22 s before switching provider on ordinary questions; one retry after a dropped connection); `+` `src/api/answer_cache.py` (answers saved to `Data/cache/answers.json`, reused only for the same contracts, code and settings; newest 60).
- **Search:** `~` `src/retrieval/fusion.py` (`dense_weight`), `+` `scripts/tune_fusion.py`; `+` `src/retrieval/clause_terms.py` and a second look in `src/agent/executor.py` before "not found".
- **Comparison was broken:** every comparison covered all 18 contracts whatever was named. `~` `src/catalog/doc_resolver.py` (`named_documents`), `src/agent/agent.py` (`plan_comparison`: 2-3 named contracts are compared from their clauses), `src/agent/tools.py` (otherwise one row per contract, only the asked fields, with sources). Starter cards and follow-up buttons ask across contracts unless one is selected.
- **Checker:** compound duties, "not X without approval", "reserves the right to", amounts with/without commas; a wrong citation is corrected when another passage fully supports the claim; the meaning check can soften a wording-only contradiction to "partly supported", never to verified, never for numbers.
- **Extraction** (`src/ingestion/extractor.py`, `src/temporal/dates.py`): termination at will in ordinary words, renewal wording, date ranges, dates in words, signature-block dates, parties as introduced. Wrong values fixed on the bundled set: payment terms for 4 contracts (GE, Sabre, ACCESS, Colocation), effective dates for JPMorgan and the E-TRADE amendment.
- **Risk flags** (`src/risk/detector.py`): all flags on the 18 contracts read against the text. 5 false alarms removed (JPMorgan, Sabre, Marqeta cure periods; Colocation renewal; Spare Backup notice length), AMX renewal added, notice in months read. 11 signals remain. UI no longer claims an uncapped-liability check.
- **Formats:** all 22 plus Spanish and a follow-up run live (24/24 pass a structure check; the first run failed about half). Missing tables are re-asked or built from the claims, CSV quoting repaired, inline lists split.
- **UI checked in the browser:** Ask, Documents, Portfolio (3 tabs), citation panel, reformat, comparison. Fixed bold text around redactions and squeezed table columns.
- **Tests:** pytest 533 passed, 4 skipped; vitest 16; lint 0 errors; build OK. `tests/test_api_server.py` depends on file order when grouped with other server tests; it passes alone and in normal order.
- **Last change:** `~` `src/agent/tools.py` — sources of the all-contracts comparison carry the clause text (the source panel said it was not sent); checked live: 15/15, 17/17 and 8/8 sources with text. Test extended in `tests/test_comparison_and_formats.py`; full suite rerun: 533 passed, 4 skipped.
- **Committed** on `ui-redesign` at the user's request (2026-12-22) as 82353fa, then pushed to GitHub: the redesign and all backend work since 2026-12-21, with the evaluation result files force-added (`experiments/` is git-ignored).
- **Demo answers pre-loaded** in the git-ignored `Data/cache/answers.json` (Foxconn termination + table, Sun timeline, VIAC Q&A, Spare Backup notice, Sun vs Guidehouse, three all-contracts tables). Any change to the contracts, answering code or model settings discards them. The Sun vs Guidehouse comparison and VIAC Q&A are labelled partly supported.
- **Not done / limits:** the accuracy runs predate the citation correction, the 22 s switch and the party rewrite; NVIDIA embeddings still unavailable; the same question can still differ between runs; risk flags checked for false alarms, not for misses; `src/api/server.py` not split.

### S-2026-12-22e — Fewer declined answers (branch `ui-redesign`, uncommitted)
- **Intent:** user: reduce declines on answerable questions (13–14 % in §6 E-04).
- **Diagnosis** (re-asked the 14 non-correct answerable questions of sets 1–2 with `scratchpad/diag.py`, which also finds where the labelled clause ranks in search): clause in the evidence but model said "not established" 6; clause not in the evidence 4 (ranks 8, 8, 18, and a "16t h" CUAD text artifact); correct or nearly correct on the re-ask (run-to-run variation) 2; verifier party misread ("regulatory authority") 1; debatable label 1.
- **Changes:** `~` `src/rag/prompts.py` rule 3 (check whether a passage answers in substance before declining, with general examples: inspection of records = audit right, indefinite term answers duration, this agreement's own heading/opening/signature date vs dates of other agreements it cites, successors-and-assigns answers assignment; partial answers; "No <kind of> provision appears in the sections of this contract that were searched." for absent provisions); `~` `src/rag/verifier.py` (that sentence counts as a not-found answer, so it is shown, not withheld); `~` `src/agent/agent.py` (one selected contract: search top_k 8, `CONTRACTLENS_SCOPED_TOP_K`); `+` 1 test in `tests/test_answer_honesty.py`. pytest 476 passed, 4 skipped.
- **Spot check (set 2, tuning questions):** 065 audit and 090 non-compete now say no such provision was found in the searched sections; a first version of the date example made 056 answer a referenced agreement's date (Dec 18, 2001, wrong) — example reworded, 056 now declines again.
- **Set 3 (50 q, 25 fresh contracts, prompt + top_k 8):** correct 80 %, wrong 8 % (4), declined 10 % (5, 4 of them withheld by the checker); absent clauses 13/13. 3 of the 4 wrong answers say "no such provision" where one exists (these would earlier have been declines).
- **Set 2 re-run (same build as set 3):** correct 76.1 → 80.4 %, declined unchanged 13.0 %; 3 declined→correct and 3 correct→declined, so run-to-run noise is as large as the effect.
- **Checker false alarms found on set 3, fixed in `src/rag/verifier.py`:** section numbers in a claim ("Section 11(b)") treated as facts; numbers inside filled-in blanks "(____30____) days"; a claim saying what the contract does not establish read as a contradiction (withheld a correct answer).
- **Set 4 (31 q, 17 fresh contracts, `--offset 75`, all of the above):** correct 87.1 %, wrong 6.5 % (2, both contracts state two dates), declined 6.5 % (2); absent 9/9. Then fixed: "May 3,2006" read as the number "3,2006" (027 withheld) — not re-measured.
- **Reading:** declines where the clause exists: 5/36, 5/33, 5/37, 2/22 on sets 1–4. Suggestive, not significant. All CUAD test contracts under 120k characters are now used; another fair test needs longer ones or new contracts (the train split was used for extraction tuning).
- **Tests:** `+` 4 in `tests/test_claim_verification.py`; pytest 480 passed, 4 skipped. Results saved as `experiments/evaluation/answer_accuracy_cuad_{set2_after,set3,set4}.json`; README table and `.env.example` updated.

### S-2026-12-22d — Answer accuracy on unseen contracts (branch `ui-redesign`, uncommitted)
- **Intent:** user: measure answer accuracy on contracts the system was not built on (§2 queue item P1).
- **Files:** `+` `scripts/eval_answers_cuad.py`: 25 CUAD test contracts (seed 7, ≤120k chars) printed to PDF as the only corpus; 2 questions per contract from 15 clause types with clear answers, every other contract one question about a clause CUAD found absent; asked through `POST /api/query` in process with the contract selected; graded by `qwen/qwen4-35b-a3b` (different family from the Nemotron answerer) against the lawyer-labelled clause text; verdict + reason saved per question.
- **Pitfall found:** importing `scripts/eval_cuad.py` sets `LLM_PROVIDER=none`, so the first pilot silently ran offline mode; the script now removes it and refuses to run without `NVIDIA_API_KEY`.
- **Pilot (3 questions):** 3 correct (Delaware law; no liability cap, correctly said absent; assignment rights), 36–62 s each.
- **Set 1 (25 contracts, 49 questions, before fixes; `experiments/evaluation/answer_accuracy_cuad.json` at that time, copy in the scratchpad):** correct 77.6 %, partially correct 4.1 %, incorrect 4.1 % (2), declined 14.3 % (7); clause present 75 % correct (n 36), clause absent 84.6 % correct and 0 incorrect (n 13); answers the app marked verified 19/20 correct; median 39 s.
- **Failures and fixes (all from this set):**
  - "In the agreement with X: which law governs this agreement?" was sent by the router to the cross-contract governing-law lookup (rule added in S-2026-12-22a): 2 of 4 refused when the extractor had missed the clause. `~` `src/agent/router.py`: rule needs a plural or "any/each/every contract".
  - Then 1 governing-law answer that the lookup had answered was withheld: `~` `src/agent/agent.py` `_FACT_PATTERNS` now catch "governs", "take effect", "date of this agreement", so the contract's extracted facts are added next to the search.
  - Verifier rejected "March 1, 2003" against "the 1st of March, 2003" (number regex missed ordinals): `~` `src/rag/verifier.py` `_NUMBER`.
  - Not fixed: Kathy Ireland endorsement — answer gave the "made as of" date (Aug 24, 1995) where CUAD labels the term start (Aug 1, 1995), and the app marked it verified. Global Energy — answer said no minimum commitment; CUAD labels a $217M funding condition and a $0.05/MMBTU commission floor (label arguable).
  - Re-asked after the fixes: governing law 4/4 correct (was 2/4); dates 15/17 (1 the Kathy Ireland date, 1 withheld by the "1st" bug, fixed after that rerun). Not a fair estimate: the fixes were made on these questions.
- **Set 2 (25 other contracts, `--offset 25`, after fixes, `experiments/evaluation/answer_accuracy_cuad_set2.json`):** 46 questions: correct 76.1 %, partially 4.3 %, incorrect 6.5 % (3), declined 13.0 %; clause absent 12/13 correct, 0 incorrect; verified-marked 18/19 correct (wrong one: ebix exclusivity said "none"); median 25 s. Misses: 2 agreement dates declined (056, 094), term declined (088), audit rights wrong/declined (065, 031), minimum commitment (057, 056), warranty (058), Taiwan law withheld (023).
- **Files saved:** set 1 → `experiments/evaluation/answer_accuracy_cuad_set1.json`; per-question answers in the scratchpad run dirs (`ans_full`, `ans_set2`), not committed.
- **Tests:** `+` 2 in `tests/test_agent_routing.py`, `+` 1 in `tests/test_claim_verification.py`; pytest 475 passed, 4 skipped.

### S-2026-12-22c — In-app embedding model (branch `ui-redesign`, uncommitted)
- **Intent:** user approved "run a small free embedding model inside the app" because every NVIDIA/OpenRouter embedding model is down or not enabled for the keys.
- **Files:** `+` `src/retrieval/local_dense.py` (`LocalEmbeddingRetriever` subclassing the NVIDIA retriever, so caching/indexing/search are shared; engines fastembed (ONNX) and model2vec; `neural_backend()` / `make_neural_retriever()`; model files in `Data/cache/models`, `/tmp` on Vercel); `~` `src/api/server.py`, `scripts/seed_database.py`, `src/api/corpus_store.py` (backend choice via the factory; deletes remove vectors of both backends); `~` `src/retrieval/neural_dense.py` (cache filename made safe for ":" — Windows refused it); `~` `scripts/eval_retrieval.py` (`--dense`); `+` `requirements-local-embeddings.txt` (fastembed 0.10.0); `+` `tests/test_local_embeddings.py` (10); `~` `.env.example`, `README.md`.
- **Library docs checked:** fastembed `TextEmbedding(model_name, cache_dir, threads)`, `passage_embed`/`query_embed`; model2vec `StaticModel.from_pretrained`/`encode` (Context7).
- **Result (§6 E-03):** neither model beat BM25 + LSA on unseen CUAD contracts; bge-small helps only on the 18 bundled contracts. bge embedding of the CUAD set took 2,404 s on this (loaded) CPU. Decision: keep it opt-in, default stays NVIDIA-else-LSA. model2vec uninstalled from `.venv`; fastembed stays installed for the opt-in; orphan potion model files (258 MB) deleted from the git-ignored cache.
- **Tests:** pytest 472 passed, 4 skipped.
- **Not verified:** the full server running with `CONTRACTLENS_DENSE=local` end to end (unit tests cover choice, caching, search); cold-start time on Vercel.
- **Observation for later:** on the 18 bundled contracts BM25 alone (0.817) beats every hybrid; on CUAD LSA adds little. Fusion weighting is worth a look.

### S-2026-12-22b — Other models; prompting; answer formats (branch `ui-redesign`, uncommitted)
- **Intent:** user: "use a different model, why keep running over NVIDIA?"; then "make sure the prompting is perfect … visually appealing, properly structured … tables, question answers, summary, essay, report … not limited to these … do the research and implement everything".
- **Models (§6 M-01):** benchmark script `scratchpad/or/bench_models.py` (app's GroundedAnswerGenerator + judge_answer). On NVIDIA's free API the current Nemotron 3.5 Super was the best available; others timed out or are not enabled for the key. OpenRouter's free non-NVIDIA models were rate-limited upstream (shared pool) at test time. No working free embedding model on either key. Changes: `~` `src/rag/nvidia_provider.py` (`DEFAULT_THINKING` per provider, OpenRouter off; OpenRouter sends `models` + `route: fallback`; `name` reports the model that served the answer); `~` `src/rag/generator.py` (with a backup: NVIDIA 1 try × 40 s; format requests call with `thinking=False`; providers accept `**kwargs`); `~` `.env.example`.
- **Research for formats:** web search on contract-management deliverables (contract abstract, obligations register, key dates, risk register) and legal memo structure (IRAC/CREAC; bottom-line-first for simple questions). Sources: sirion.ai contract abstraction, dealhub.io glossary, gov.uk Contract Management Playbook, Columbia Law IRAC/CRAC/CREAC handout, Monash legal memo sample.
- **Formats:** `+` `src/rag/formats.py`: 21 formats (memo, abstract, risk register, obligations register, timeline, comparison, table, Q&A, checklist, steps, executive summary, TL;DR, summary, bullets, report, essay, plain English, glossary, negotiation points, email/letter, slides, CSV/JSON) + 19 languages; only the detected format's instruction is added (`build_rag_user_prompt`). `~` `src/rag/prompts.py` rule 5 "Answer Style" (bold first-sentence answer, no "#/##", tables for comparisons, short quotes, no "passages/E1–E8", lengths) and rule 6 (one claim per table row/item; "Section" column = section number).
- **Follow-ups:** `QueryRequest.previous_query`; `_resolve_followup` in `src/api/server.py` rewrites a format-only follow-up as "<previous question> (<follow-up>)"; `search_query()` strips format words for search (`src/agent/tools.py`); `wants_contract_facts()` adds the contract-details lookup and room for 6 facts for document formats (`src/agent/agent.py`, `src/rag/prompts.py`). Frontend sends `previous_query`; **Reformat** buttons (Table, Summary, Q&A, Plain English, Checklist, Memo, Report, Email) under the last answer (`ChatView.jsx`).
- **Renderer** (`frontend/src/features/chat/renderMarkdown.jsx` + `design/workspace.css`): numbered lists, `- [ ]` checklists, block quotes, rules, fenced code (CSV/JSON), inline formatting in table headers, ragged rows, redactions `[*****]` shown as a "redacted" marker (were rendered as `[*]`).
- **Bugs found by the live format runs and fixed:** format words diluted search (memo said Spare Backup had no termination right); empty "Evidence" table columns and id-only "Section" cells (`drop_empty_table_columns` in `src/rag/generator.py`); "Article" read as a party (`_ACTOR_STOP` in `src/rag/verifier.py`); polarity checked against the first modal of a two-clause sentence ("may not use …, provided that … shall provide notice") → `_modal_clauses`; 162 s fallback when reasoning consumed the token budget on NVIDIA and OpenRouter.
- **Tests:** `+` `tests/test_answer_formats.py` (39), `+` 2 in `tests/test_claim_verification.py`; frontend `+` 5 renderer tests. pytest 462 passed, 4 skipped; vitest 15 passed; lint 0 errors; build OK.
- **Not done / not verified:** answer accuracy of each format beyond the 6 live checks; abstract still misses fields the 6 retrieved passages do not cover (AMX effective date / termination shown "Not stated"); answers 51–81 s on the free API; screenshots of the chat at device-pixel-ratio 2 showed only a quarter of the page (structure verified through the DOM instead).

### S-2026-12-22a — "Fix it here": search and answer fixes behind the Spare Backup miss (branch `ui-redesign`, uncommitted)
- **Intent:** fix questions like "How many days' notice does Spare Backup need to give HP to terminate?" (answered "not established"; the contract says 60 days, SOW addendum §3.2, p.28; HP's own right is 30 days, §17.1, p.14).
- **Causes found (trace in `/api/query` → `trace.steps`), each fixed:**
  1. Extracted facts reach the answer capped at 3, in fixed order (governing law, effective date, payment, termination): the termination fact (§17.1) was always cut. `~` `src/rag/prompts.py`: facts ranked by overlap with the question before the cap; the cap applies only when there are passages (fact-only answers get all 10 slots).
  2. Passages entered the prompt in page order, so with more passages than slots the last pages (the addendum) were cut. `~` `src/rag/prompts.py`: passages in search-rank order.
  3. Party names dominate scoring inside their own contract. `~` `src/retrieval/lexical.py`: scoped IDF (rarity judged within the searched contracts). `~` `src/retrieval/fusion.py`: optional name dropping (off by default, §6 R-02).
  4. Only 5 passages per single-contract search; the addendum ranked 6th. `~` `src/agent/router.py`, `src/agent/planner.py`: 6 (`CONTRACTLENS_SEARCH_TOP_K`). 8 was tried: meaning-check time rose to ~24 s per call and it was skipped on one answer (budget), so 6.
  5. Any "does not establish" anywhere made an answer a refusal. `~` `src/rag/verifier.py`: a refusal must open the answer or have no supported claims.
  6. Bare ids "(E1–E8)" left in answers. `~` `src/rag/generator.py` `strip_evidence_ids`.
- **Cross-contract questions:** "Which contracts are governed by New York law?" took 93–123 s and once listed SCYX as New York because of a stray "(New York)" (meaning check passed it). `+` lookup `contracts_with_governing_law` (`src/graph/query.py`, `src/agent/tools.py`, router rule in `src/agent/router.py`); general router pattern for "which contracts … renewal / termination notice / payment terms". Now New York: GE–TPI only, 14 s; California: all 5, 22 s.
- **Renewal data fixed:** the lookup listed 2 auto-renewing contracts; the contract details said 9. Text check: 8 renew automatically (Access–E-TRADE, Guidehouse, Robertson, Spare Backup, Sun, TNS, Square–Marqeta, Foxconn); Colocation only allows an agreed extension. Causes: `raw_value` was the block's first 120 chars (often without the renewal words) and `src/graph/builder.py` matched only the bare word "renew". `~` `src/ingestion/extractor.py` `_extract_renewal_language`: clearest phrase first, stores the renewal sentence (`_clause_sentence`), a mere mention is "Renewal term mentioned (automatic renewal not shown)" unless its sentence says successive/automatic; `~` `src/graph/builder.py` checks that label and `renew\w*`. Same trigger phrases, so CUAD renewal detection is unchanged by construction. 18 samples: other extracted fields unchanged (dump diff 0).
- **Tests:** `+` 3 in `tests/test_bm25_stemming.py` (scoped IDF, name dropping), `+` 5 in `tests/test_answer_honesty.py`, `+` 2 in `tests/test_agent_routing.py`, `+` 1 in `tests/test_extraction_generalisation.py`. pytest 422 passed, 4 skipped. The sample-name guard caught "Spare Backup" in two new comments (replaced with "Acme").
- **Live (API restarted, NVIDIA primary):** Spare Backup → supported, 60 days §3.2 p.28 plus note on HP's 30-day §17.1; Foxconn law California p.13; AMX payment p.3; VIAC assignment refused (correct); New York → GE–TPI; California → 5; renewal → all 8, cited. NVIDIA calls were erratic (errors / empty answers retried): answers took 14–113 s; once the meaning check was skipped for time.
- **Environment note:** heavy CPU load from programs not started here (14 `Rscript` processes and `Downloads\acm\bench\hnsw_sweep.py`); one evaluation run hit its 30-min limit and was rerun with fewer settings. Not touched.
- **Not done:** name-dropping stays off; party-trigger rule still reads "contracts with X" as a party name ("List contracts with a termination notice of 30 days").

### S-2026-12-21i — Live check of API and LLM ("Everything perfect now?")
- **Health (`/api/health`):** healthy; chat `nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b` available; backup `openrouter:nvidia/nemotron-3.5-super-vl:free` available; all circuits closed; neural embeddings still down on NVIDIA's side ("DEGRADED function", retried every 10 min), search on BM25 + LSA. Web :5173 HTTP 200. Only logged error: the embeddings outage.
- **Live questions (`/api/query`, provider NVIDIA, backup not needed):**
  - AMX–Best payment terms: supported, verified, p.3, 43 s. Correct.
  - "Which contracts are governed by New York law?": partially supported, meaning check 4/4 supported, 123 s; names GE–TPI only, which matches the extracted data (only doc_05 is New York). Its last sentence refers to an unseen "passage" (awkward wording).
  - Foxconn CEO salary: refused (insufficient evidence), 21 s. Correct.
  - Spare Backup notice to HP: "not established", 23 s. The contract gives HP (not Spare Backup) a 30-day termination right (§17.1, p.14; also in the extracted data) — the refusal is defensible but search did not surface §17.1. Open: retrieval misses while embeddings are down.
  - Streamed "Can either party assign the VIAC NDA without consent?": events status/trace/token/complete; refused; the NDA has no assignment clause (checked: no "assign" in the PDF). Correct.
- **Bug fixed:** removing `[E#]` ids left "( through)" in answers when the model wrote "([E1] through [E8])". `~` `src/rag/generator.py` `strip_evidence_ids` removes id runs and the empty brackets they leave. +1 test in `tests/test_answer_honesty.py`. pytest 411 passed, 4 skipped. API restarted.
- **Not done:** cross-contract questions are slow (123 s); the Spare Backup retrieval miss.

### S-2026-12-21h — Light stemming for keyword search (branch `ui-redesign`, uncommitted)
- **Intent:** user: "Add stemming here" (follow-up to the "governs" ≠ "Governing" miss in S-2026-12-21g).
- **Change:** `~` `src/retrieval/lexical.py`: `stem()` — small suffix stripper, own code, no dictionary (‑ies/‑ied→y, ‑ication→y, ‑ation→at, ‑ion, ‑ing, ‑ed, ‑es after ch/sh/x/z, ‑s except ss/us/is, undoubling, final ‑e; only alphabetic words of 5+ letters; numbers untouched). `tokenize(text, stem_words)` and `BM25Retriever(stem_words=)`; default from `CONTRACTLENS_BM25_STEM` (on). Applies to chunk text, queries and section titles alike.
  - `+` `scripts/eval_retrieval.py` (CUAD + bundled benchmark, BM25 and hybrid LSA, stemming off/on); `+` `experiments/evaluation/retrieval_results.json`; `+` `tests/test_bm25_stemming.py` (16); `~` `.env.example`.
- **Results:** §6 R-01. Run time 580 s. Hybrid with NVIDIA embeddings not measured (embeddings outage); LSA stands in.
- **Checks:** pytest 410 passed, 4 skipped (183 s). Live (API restarted): "What law governs the Foxconn agreement?" → supported, "governed by the laws of the state of California", cited p.13, meaning checked.
- **Limits:** the 40-question benchmark was written on the bundled PDFs; CUAD queries are category descriptions, not user questions. Gains are small (+1.4 to +3.3 points R@5) and mixed by clause type.

### S-2026-12-21g — OpenRouter key: tested and wired in as backup chat provider (branch `ui-redesign`, uncommitted)
- **Intent:** user supplied an OpenRouter API key ("try this OpenRouter API key").
- **Key handling:** stored only in git-ignored `.env` (`OPENROUTER_API_KEY`); never in code, docs or this file. It was pasted in chat, so it should be rotated.
- **Probe (command output):** `GET /api/v1/key` OK, `is_free_tier: true`, free-model requests 50/day (0 used at start). 14 free chat models listed; 2 free embedding models (`nvidia/nemotron-3.5-embed-1b:free`, `-8b:free`).
  - Chat `nvidia/nemotron-3.5-lightning:free`: with reasoning on, all 300 tokens went to reasoning and the answer was empty; with `reasoning: {"enabled": false}` correct answer in 1.1 s.
  - Embeddings `nvidia/nemotron-3.5-embed-1b:free`: HTTP 504 "upstream fetch timed out" for 64 and for 4 inputs (same NVIDIA backend as the outage in S-2026-12-21f).
- **Change:** `~` `src/rag/nvidia_provider.py` (provider settings by class: env prefix, endpoint, reasoning switch, own breaker; `+` `OpenRouterProvider`, default model `nvidia/nemotron-3.5-super-vl:free`, fallbacks `z-ai/glm-5.3:free`, `google/gemma-4-31b-it:free`); `~` `src/rag/resilience.py` (`backup_chat_breaker`); `~` `src/rag/generator.py` (`FailoverLLMProvider`: primary, then backup if time is left and the request was not cancelled; `name` = provider that wrote the last answer; factory wraps NVIDIA with the backup when `OPENROUTER_API_KEY` is set, `CONTRACTLENS_LLM_BACKUP=off` disables, `LLM_PROVIDER=openrouter` makes it primary); `~` `src/api/server.py` (`/api/health` shows `backup_provider` and the backup circuit); `~` `tests/conftest.py` (blank OpenRouter key in tests); `+` `tests/test_llm_backup.py` (6); `~` README, `.env.example`, `docs/DEPLOY_VERCEL.md`.
- **Results:** pytest 393 passed, 4 skipped. Live backup check: §6 L-02. One full run took 413 s; a rerun with `--durations` took 58 s with no slow test, so the slow run was machine load, not code.
- **Restart note:** the app had stopped both dev servers at the end of the previous turn (14:02); both restarted (API :8000, web :5173). `/api/health` lists `backup_provider: openrouter:nvidia/nemotron-3.5-super-vl:free`, backup model available.
- **Found during the live check — governing-law miss on the Foxconn MSA:**
  - "What law governs the Foxconn agreement?" answered "not established" (pages 8–12 retrieved). The contract states California on p.13: "construed in accordance with the laws of the state of California".
  - Cause 1 (extraction): layout analysis split that sentence over two blocks ("...the laws" | "of the state of California..."); the extractor read one block at a time. Fix: `~` `src/ingestion/extractor.py` `_extract_governing_law` reads each block plus the first 200 chars of the next. +1 test in `tests/test_extraction_generalisation.py`. 18 samples: only change Foxconn None → California (15 of 18 now found). CUAD (`scripts/eval_cuad.py`): train governing law R 0.850 → 0.869, P 1.0 unchanged; test unchanged (P 0.971 R 0.819); all other fields unchanged; 0 errors.
  - Cause 2 (retrieval, NOT fixed): BM25 `tokenize` in `src/retrieval/lexical.py` does no stemming, so "governs" does not match "Governing"; with neural embeddings down (LSA only) nothing bridges it. Rephrased "What is the governing law of the Foxconn agreement?" → supported, "California", cited p.13, meaning checked. Proposed fix: light stemming in BM25, evaluated before/after.
- pytest after the extractor fix: 394 passed, 4 skipped.
- **Not done:** embeddings fallback through OpenRouter (its free model is down too, and 2,114 chunks at 32 per batch would use most of the 50/day quota); not checked: the running dev server with the backup (restart needed).

### S-2026-12-21f — "Fix everything, then audit for production grade" (done, branch `ui-redesign`, uncommitted)
- **Intent:** user asked to fix the open backend items and then audit whether the app is production grade for a portfolio.
- **Step 1, LLM resilience (done):**
  - `+` `src/rag/resilience.py`: per-request deadline (contextvars, crosses `asyncio.to_thread`), Retry-After (seconds or HTTP date, capped at 20 s), full-jitter back-off, circuit breakers for chat and embeddings (5 consecutive failures → 30 s pause, one trial call).
  - `~` `src/rag/nvidia_provider.py`: uses all of the above; 3 attempts by default (`NVIDIA_MAX_ATTEMPTS`); no sleep after the last attempt; 401/400-type errors are not retried and do not trip the breaker; per-call `thinking=False`.
  - `~` `src/retrieval/neural_dense.py`: same protection for embeddings; outages raise as `transient` and are no longer cached as zero vectors (only an input the provider refuses gets the zero vector).
  - `~` `src/api/server.py`: each question runs inside a 110 s budget (`CONTRACTLENS_QUERY_BUDGET_SECONDS`); `/api/health` shows breaker state and warns while the chat circuit is open.
  - `+` `tests/test_llm_resilience.py`: 13 passed.
- **Step 2, meaning check for answers (done):**
  - `+` `src/rag/judge.py`: one extra model call per live answer judges each claim against only the passages it cites (`supported` / `not_supported` / `contradicted`), plus `answers_question` and `unsupported_content`. Runs with reasoning off; skipped (and reported) when offline, disabled (`CONTRACTLENS_ANSWER_JUDGE=off`), failed, or under 15 s left in the budget. It can only make a status stricter.
  - `~` `src/rag/verifier.py`: `summarize_results` and `apply_judge` split out of `verify_all_claims`.
  - `~` `src/agent/tools.py`, `src/agent/executor.py`: metadata `meaning_checked` and `judge`; `verified` now also requires `meaning_checked`.
  - `~` `frontend/src/App.jsx`, `features/chat/ChatView.jsx`: new label "Facts match the clauses · meaning not checked".
  - `+` `tests/test_answer_judge.py` (12 passed); `~` `tests/test_phase_a_safety.py`, `tests/test_accuracy_2026_12.py`, `tests/test_hardening_2026_12.py` (fake `_post` takes `timeout`; new not-verified case).
  - Full suite: 355 passed, 4 skipped (93 s) after the fixes (command output).
  - Live check, 3 questions against the running API: all `meaning_checked=True`, judge found no unsupported claims; total 31–39 s per question; judge adds 7.9 s on average (`/metrics`: judge 23.6 s / 3 calls, answer 76.3 s / 3 calls).
- **Step 3, repository hygiene (done):**
  - Local machine paths removed: 6 experiment scripts now find `Data/raw` relative to the repo; `file:///c:/Users/...` links in `AGENTS.md`, `Data/corpus_report.md` and 3 experiment READMEs are now relative links. `tests/test_no_corpus_specifics.py` now also scans `experiments/`, `docs/`, `Data/` and top-level `.md` files.
  - `+` `Data/SOURCES.md`: SEC EDGAR source URL for each of the 18 sample PDFs, read from the footer printed on each PDF.
  - `+` `LICENSE`: MIT, holder "Hardik Gautam" (from the git author name); sample PDFs and the reranker model files are excluded from it. Owner can change the licence.
  - `-` `experiments/reranking/.cache/__MACOSX/` (macOS archive metadata, 6 files, untracked with `git rm --cached` and deleted). The FlashRank model itself (4.8 MB) is kept: the optional reranker tests load it offline.
  - `~` `.gitignore`: `__MACOSX/`, `Data/external/`.
- **Vercel dry run (done, partial):** production deps installed as Linux wheels for CPython 3.12 (`pip install --target ... --platform manylinux2014_x86_64 --only-binary=:all: -r requirements.txt`): 366 MB (scipy 137 MB with libs, pymupdf 64, sklearn 49, numpy 69 with libs); app code 0.6 MB. Under the 500 MB function limit. App import ~1.0 s locally (`python -X importtime -c "import api.index"`). Not measured: cold start against real Neon, Vercel's own build.
- **CUAD baseline (test split, 102 contracts, before any extractor change)** — `scripts/eval_cuad.py`, 167 s, 0 crashes:

  | Field | Precision | Recall | Notes |
  | :--- | ---: | ---: | :--- |
  | governing_law | 0.98 | 0.60 | 50 right, 1 wrong, 32 missed |
  | effective_date | 0.85 | 0.42 | vs labelled Effective or Agreement Date |
  | parties | 0.93 | 0.77 | ≥1 party matches a labelled name |
  | renewal (detection) | 0.94 | 0.58 | |
  | expiration (calendar date) | – | 0.00 | 8 contracts with a calendar end date |
  | termination for convenience | – | 0.00 | 29 contracts have one |

  A first run gave lower recall because the PDF printer in the script dropped ~31 % of the text (fixed text box per page); fixed with PyMuPDF Story layout (99.6 % of characters kept on 40 contracts). Diagnosis of misses uses CUAD's train split, not the test split.
- **Independent audit (done):** verdict "production-grade for a portfolio, with specific gaps". Findings, ranked: (1) anonymous queries can exhaust the free LLM quota (120/min limit shared with all endpoints; stream skips the answer cache); (2) owner cannot reach the admin key prompt on the deployed setup (403 never triggers it; admin buttons shown to viewers; failures silent); (3) failed/in-progress load in Postgres mode looks like an empty corpus (200 + `[]`); (4) stopped/disconnected queries keep running in worker threads; (5) streaming is simulated after the answer is complete; (6) `verified` true with the judge switched off; (7) structured answers carry `grounding_status=supported`; (8) silent load/mutation errors in the UI; (9–11) hardening, code residue ("Phase N", "10/10 Enterprise" comments, session-named test files), accessibility details.
- **Extractor improvements from unseen contracts (done).** Misses diagnosed on CUAD's *train* split (120 contracts), then scored once on the *test* split. Changes:
  - `~` `src/ingestion/reconstructor.py`: ligature characters (ﬀ, ﬁ, ﬂ, ﬃ, ﬄ, ﬅ, ﬆ) expanded when reading PDFs ("Eﬀective" matched nothing). The 18 sample parses contain none (checked), so no cache bump.
  - `~` `src/temporal/dates.py`: `find_dates()` returns every complete date with its position.
  - `~` `src/ingestion/extractor.py`: effective date = date next to an "effective / made as of / entered into / dated" cue (not the first date in a page-sized block); governing law covers governed/construed/interpreted/enforced "… the laws of", with a list of US states and common jurisdictions matched in any case; termination notice reads "N days' prior written notice" and prefers a termination-for-convenience clause; calendar expiration from "expire on / continue until / ending on" in sentences about the agreement, skipping notice, payment and defined-period sentences.
  - `~` `scripts/eval_cuad.py` scorer fixes: blank template dates ("this ___ day of ____, 2004") are not dates (a lenient parser had filled in today's month/day); expiration labels count every date in the labelled clause; train ids carry a `_N` suffix.
  - `+` `tests/test_extraction_generalisation.py` (14 passed).
- **CUAD test split, 102 contracts, same scorer before/after** (before = rules at `HEAD` with the corrected scorer; after = `experiments/evaluation/cuad_results.json`, sha256 prefix shown in §6):

  | Field | Before P / R | After P / R |
  | :--- | :--- | :--- |
  | governing_law | 0.98 / 0.60 | 0.97 / 0.82 |
  | effective_date | 0.83 / 0.44 | 0.86 / 0.73 |
  | parties | 0.92 / 0.76 | 0.92 / 0.76 |
  | renewal (detection) | 0.94 / 0.58 | 0.94 / 0.58 |
  | expiration (calendar date) | – / 0.00 | 1.00 / 0.38 |
  | termination for convenience | – / 0.00 | 1.00 / 0.24 |

  0 crashes on 102 unseen contracts. An intermediate expiration rule scored 0.33 precision on test and was tightened using train errors only (defined "Contract Year" periods); recorded here because the test split was then seen twice for that field.
- **Effect of the new extraction rules on the 18 sample contracts** (old rules at `HEAD` vs new, parsed from `Data/raw`): 8 values changed, each checked against the contract text — AMX governing law "State" → "Texas"; Colocation governing law none → "Singapore" and its 90-day "termination notice" (actually a data-migration notice) removed; Karman effective date 2020-09-07 (the parent agreement's date) → 2022-10-27 (the amendment's own date); E*TRADE 30-day notice now typed Convenience ("with or without cause"); new notice periods for Software License–ACCESS (30, standard), Spare Backup–HP (30, convenience), Square–Marqeta (90, convenience, "for any reason or no reason"). No regressions found.
- **Audit fixes, backend (done):**
  - Question quotas (`src/api/auth.py` `check_query_quota`): per visitor 6/min and 100/day, whole site 1,500/day (`CONTRACTLENS_QUERY_RATE_LIMIT`, `_DAILY_LIMIT`, `_GLOBAL_DAILY_LIMIT`); admins exempt; cached answers do not count; shared through `cl_rate` in Postgres via new `counter_hit()` (day rows keyed `w86400:`), in memory otherwise.
  - At most 4 questions at once per instance (`CONTRACTLENS_MAX_CONCURRENT_QUERIES`), as expiring leases; 503 + Retry-After when full.
  - Stop / disconnect sets a cancel flag (`resilience.cancellable`): no further model calls are sent.
  - `/api/query/stream` replays cached answers and sends the checked answer once (no simulated typing).
  - Data endpoints answer 503 "still loading" / "could not be loaded" instead of an empty list; authentication still answers first.
  - `verified` needs the meaning check to have run (judge off → never "checked"); comparison tables are at most `partially_supported`.
  - `+` `GET /api/session` (caller's role for the UI).
  - `+` `tests/test_public_demo_limits.py` (12 passed).
- **Audit fixes, frontend (done):** key dialog (`components/common/KeyDialog.jsx`) replaces `window.prompt` and also opens on 403 for changes; upload/remove/clear shown only with an admin key (rail key button to enter one); toasts (`components/common/Toaster.jsx`) for failed loads, removals, clears; quota/busy reasons shown in the chat; "still loading" banner that retries by itself. Checked in the in-app browser: banner shown during API start, then contracts appear without a reload.
- **Re-audit after fixes (done):** all original findings fixed or mostly fixed; new issues found and then fixed: a rejected key was kept in sessionStorage (now dropped; the rail key button validates through `/api/session`); a replaced key dialog left a request waiting (one dialog at a time); a slot could be held for up to 140 s if a request was cancelled before its worker started (released now); a "busy" 503 used up quota (slot taken first now). Focus is trapped in dialogs and the palette (`useFocusTrap`). Not done: splitting `server.py`; `/docs` stays public on purpose (README says so).
  - `+` `frontend/src/__tests__/api.test.js` (4 tests); `tests/test_public_demo_limits.py` now 15.
- **Embeddings outage found and fixed:** `/metrics` showed 455 HTTP 400 embedding calls; a direct call returned `DEGRADED function cannot be invoked`. NVIDIA reports its outage as 400, which the code treated as "passage refused" and cached as a zero vector: all 1,985 cached vectors were zeros, so neural retrieval contributed nothing. Fixes in `src/retrieval/neural_dense.py`: outage-worded 400s are transient; if more than half of a batch is "refused", nothing is cached and the batch counts as an outage. `src/api/server.py`: background warm-up retries every 10 min (6 times), and `/api/health` says "neural embeddings unavailable; retrying in 10 min" instead of "warming up". Zero rows purged from `Data/cache/embeddings_*.npz` (now empty; backup at the session scratchpad `embeddings_backup.npz`). +2 tests in `tests/test_llm_resilience.py`. Embeddings must be re-built once NVIDIA's model recovers (automatic on the next successful warm-up).
- **Final checks (command output):** pytest 387 passed, 4 skipped; vitest 11 passed; oxlint 0 errors; `vite build` OK (main JS 422 kB); `npm audit --omit=dev` 0 vulnerabilities; `pip-audit -r requirements.txt` no known vulnerabilities.
- **Files also changed in this step:** `~` 42 `src/` files (docstring "Phase N" tags and "10/10 Enterprise" comments removed; no code change); tests renamed: `test_accuracy_2026_12.py`→`test_answer_quality_regressions.py`, `test_hardening_2026_12.py`→`test_hardening_regressions.py`, `test_eradication_audit.py`→`test_no_hardcoded_entities.py`, `test_phase_a_safety.py`→`test_answer_honesty.py`, `test_phase_b_correctness.py`→`test_dates_and_amendments.py`; `docs/agent-context/`→`docs/internal/agent-context/`, `docs/AUDIT_FINDINGS.md`→`docs/internal/AUDIT_FINDINGS.md` (links updated in `AGENTS.md`, `.agents/`, README, experiments); `~` `docs/DEPLOY_VERCEL.md` (limits, admin key button).
- **Docs:** `~` `README.md` (how answers are checked, resilience settings, licence section), `~` `.env.example` (`NVIDIA_MAX_ATTEMPTS`, `CONTRACTLENS_QUERY_BUDGET_SECONDS`, `CONTRACTLENS_ANSWER_JUDGE`).
- **Independent audit:** started as a read-only subagent review of the working tree (security, robustness, honesty, code quality, operability, frontend).
- **Step 4, CUAD evaluation (in progress):** user approved downloading CUAD `data.zip` (18.3 MB, github.com/TheAtticusProject/cuad, CC BY 4.0) into git-ignored `Data/external/cuad/`. `+` `scripts/eval_cuad.py` prints CUAD test contracts to PDF, runs the app's reconstruction and extraction, and scores governing law, effective date, parties, and renewal / expiration / termination-for-convenience detection against the lawyers' labels.

- Archived (verbatim) in [`docs/chronicle_archive/2026-12_session_log.md`](chronicle_archive/2026-12_session_log.md): S-2026-12-21e; S-2026-12-21d; S-2026-12-21c; S-2026-12-21b; S-2026-12-21; S-2026-12-19b; S-2026-12-19; S-2026-12-18d; S-2026-12-18c; S-2026-12-18b; S-2026-12-18; S-2026-12-17

## 14. Glossary
| Term | Meaning |
| :--- | :--- |
| NIM | NVIDIA Inference Microservices (hosted LLM and embedding API) |
| RRF | Reciprocal Rank Fusion of BM25 and dense rankings |
| LSA | Latent Semantic Analysis (TruncatedSVD on TF-IDF), the offline dense retriever |
