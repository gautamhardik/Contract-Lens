# Project Chronicle — ContractLens

> **Last updated:** 2026-12-19 · **Status:** IN-PROGRESS (Phases A, B and the Vercel/Neon storage redesign done on branch `phase-a-safety`, not committed, not deployed) · **Headline result:** 329 tests pass (+4 Postgres tests on PGlite); committed and pushed on `phase-a-safety` (not merged); pip-audit clean; findings in [`docs/AUDIT_FINDINGS.md`](AUDIT_FINDINGS.md)
> **Full history:** [`docs/chronicle_archive/`](chronicle_archive/) (none yet)

**How to read this file.** Sections 0–2 tell you where things stand right now. Sections 3–7 describe the system, its inputs, outputs and results. Sections 8–11 are the lessons. Section 13 is the session log.

---

## 0. Briefing (read this first)
- **Task:** ContractLens is a contract Q&A and analysis app. You ask questions about business contracts (PDFs) and get answers that cite the clause and page. It also extracts obligations, deadlines, amendments and risk signals.
- **Where we are:**
  - The repo was cloned at `90a1422` and audited on 2026-12-17 (`docs/AUDIT_FINDINGS.md`).
  - Phases A (safety) and B (correctness) were fixed on 2026-12-18 on branch `phase-a-safety`, uncommitted.
  - Phase C (2026-12-18/19): the corpus can now live in Neon Postgres + Vercel Blob (`src/storage/`). The app is ready to deploy on Vercel's free tier (`docs/DEPLOY_VERCEL.md`) but has not been deployed.
  - 326 backend tests pass, plus 4 Postgres tests run on PGlite; 7 frontend tests pass (§13).
- **What the system is:**
  - Our own code: a FastAPI backend with rule/regex extractors, a BM25 + dense hybrid retriever, a tool-calling agent, an LLM answer step with a claim "verifier", and a React/Vite frontend.
  - Borrowed: PyMuPDF, rank-bm25, scikit-learn (LSA), NVIDIA NIM (LLM and embeddings), and FlashRank (optional reranker).
- **Main strategic fact:** the code was tuned to the 18 bundled PDFs.
  - The known special cases are removed, and `tests/test_no_corpus_specifics.py` guards against new ones.
  - The historical benchmark numbers are still not evidence of accuracy, and accuracy on unseen contracts has not been measured yet.
- **Next decision (user):** which audit fixes to do first. The recommended order is in §2.
- **Rules you must not break:** see §8.

## 1. Project Overview
| Item | Value |
| :--- | :--- |
| Goal | Grounded contract Q&A with page-level citations, plus obligations, amendments, risk and portfolio views |
| Repo | https://github.com/gautamhardik/Contract-Lens (local clone: this folder) |
| Success metric | Defined in README as the `scripts/evaluate.py` gate (≥85 % correct, 100 % refusals). No result file is committed, so it is [UNVERIFIED]. |
| Constraints | Free services only, non-commercial portfolio (owner, 2026-12-18): Vercel Hobby, Neon free, Vercel Blob, NVIDIA free API, OCR.space free key. The corpus lives on local disk, or in Postgres + Blob when `DATABASE_URL` is set; each process holds an in-memory index snapshot. NVIDIA is optional (offline extractive mode without it). |

## 2. Current State & Next Steps
**Live / pending:** Phases A and B and the hosted-storage redesign are reviewed, committed (`0060cb9`) and pushed to `origin/phase-a-safety` (2026-12-19); not merged, not deployed. Nothing is running.
**Prioritised queue** (detail in `docs/AUDIT_FINDINGS.md`; Phase A and B items are marked fixed there):
1. **[P0]** Merge PR #1 (`phase-a-safety` → main): CI green 2026-12-21 (user's call). Optional: add the `NVIDIA_API_KEY` repository secret so the answer-quality gate runs.
1b. **[P0]** Deploy on Vercel, following `docs/DEPLOY_VERCEL.md`. The user creates the accounts and keys (Vercel, Neon, Blob, and optionally NVIDIA and OCR.space), then runs `scripts/seed_database.py`. *Done when:* `/api/health` on the deployment reports healthy with 18 documents. Not checked yet: function bundle size under 500 MB (estimated about 310 MB), cold-start time on Vercel, and Neon/Blob free limits [UNVERIFIED].
2. **[P1]** External evaluation: a labelled set the rules were not tuned on (e.g. CUAD), precision and recall per extractor, and answer accuracy with a live LLM. *Done when:* the numbers are in §6 with their source.
3. **[P1]** An entailment check (NLI or LLM judge) for answer sentences, on top of the deterministic party, polarity and quantity checks.
4. **[P2]** Remaining Phase C work: tenancy and SSO, LLM resilience (circuit breaker, Retry-After), tracing. Storage, OCR and shared rate limits are done (§13 S-2026-12-18d).
5. **[P2]** Repo hygiene that needs a decision: the bundled third-party PDFs and the committed model cache, and a LICENSE file.

**Open decisions for the user:**
- When to commit.
- Phase C hosting is decided (2026-12-18): Vercel Hobby, non-commercial use confirmed; Neon for the database; free services only. pgvector is not used: at this corpus size the vectors are kept in Postgres and searched in memory.
- Whether to download CUAD for evaluation.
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
| UI | React/Vite single page | ours | `frontend/` |

## 4. Inputs
| Input | Location | Size | Notes |
| :--- | :--- | :--- | :--- |
| Sample contracts | `Data/raw/*.pdf` | 18 PDFs, 696 pages (`Data/corpus_manifest.json`) | SEC EDGAR exhibits [source per file UNVERIFIED]. They contain business contact emails and phone numbers. No provenance file. |
| Reranker model | `experiments/reranking/.cache/` | 4.4 MB ONNX + `__MACOSX` junk | Committed to git |

## 5. Outputs & Artifacts
| Artifact | Location | Status |
| :--- | :--- | :--- |
| Audit findings | `docs/AUDIT_FINDINGS.md` | Written 2026-12-17 |
| Parse cache | `Data/cache/` (gitignored) | Built locally, 18 docs in 301.6 s |

## 6. Results Ledger
| ID | Date | What changed | Result | Δ vs best | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| A-04 | 2026-12-19 | Vercel/Neon storage redesign (same branch) | pytest 326 passed, 4 skipped (48 s, warm cache); `test_postgres_store.py` 4 passed on PGlite; seed 18 docs in 2 s, cold first request 4.3 s; OCR.space live call returned exact text; pip-audit clean; vitest 7, build OK | +9 tests (4 run only with Postgres) | Pending review |
| A-03 | 2026-12-18 | Phase B fixes (same branch) | pytest 321 passed (490 s); vitest 7 passed; live check confirmed the XSS fix and the delete purge | +51 tests | Pending review |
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
- The full list is in `docs/AUDIT_FINDINGS.md`.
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
### S-2026-12-21 — CI green; quality gate made conditional
- **CI on `3f9bca8`** (runs 50164693703 push, 50164697053 PR): `test` and `postgres-store` passed in both; `answer-quality-gate` skipped (it runs on `main` only). PR #1 mergeable.
- **Found:**
  - `gh secret list` shows no repository secrets. On `main`, `answer-quality-gate` would run `evaluate.py llm --gate` without a key, fall back to extractive answers and fail the 85 % threshold.
  - `main` CI had already failed on its last 3 commits (`90a1422`, `f88a067`, `9edf576`) because of the hardcoded test paths fixed in S-2026-12-19b.
- **Fix:**
  - `~ .github/workflows/ci.yml`: the first step checks `NVIDIA_API_KEY`; without it, it writes a `::notice` and every later step is skipped.
  - `~ README.md`: Quality section explains this.
  - **[RAN]** the YAML parses (7 steps, 6 conditional); the shell check gives `enabled=false` for an empty key and `enabled=true` for a set one. The job itself only runs on `main`, so it was not exercised in CI.
- **Next:** the user merges PR #1. Optionally add the `NVIDIA_API_KEY` secret to run the gate; then deploy per `docs/DEPLOY_VERCEL.md`.

### S-2026-12-19b — Pull request and CI fix
- **Intent:** the user asked to open a PR. It is open: https://github.com/gautamhardik/Contract-Lens/pull/1 (base `main`).
- **CI result** (run 50151810055, job `test`): 16 failed and 10 errors, all `FileNotFoundError` for `c:\Users\hiten\Downloads\ContractLens\Data\raw`. The `postgres-store` job passed.
- **Cause:** five test modules hardcoded an absolute Windows path. Locally they passed by reading an older copy of the project in another folder; on Linux CI the path does not exist. This was an open audit item (1.9).
- **Fix:**
  - `~ tests/test_{canonical_reconstruction,chunking_evaluation,evidence,intelligence_extraction,obligation_temporal}.py`: `RAW_DIR` is now relative to the repository.
  - `~ tests/test_no_corpus_specifics.py`: `test_no_machine_specific_paths` guards `src`, `tests`, `scripts` and `api`.
- **[RAN]** the affected modules plus the guard: 59 passed (44 s).
- **CI on `b8ff085`** (run 50153193872): pytest passed. Frontend `npm test` failed with `TypeError: Cannot read properties of undefined (reading 'bind')` in `undici/lib/interceptor/decompress.js`. CI ran Node 20, but jsdom 31.3.0 needs `^22.22.2 || ^24.15.0`, vitest 5.1.2 needs Node 22+, and undici 8.14.1 needs ≥22.19 (all from the installed `package.json` engines). It passed locally on Node v24.18.0.
- **Fix:**
  - `~ .github/workflows/ci.yml`: node-version 24.
  - `~ frontend/package.json`: `engines.node` set.
  - `~ docs/DEPLOY_VERCEL.md`: set Node 24.x on Vercel.
  - **[RAN]** locally: vitest 2 files / 7 tests passed; build OK.
- **Open:** CI result for this push; experiment scripts outside CI still hold local paths.

### S-2026-12-19 — Pre-commit review and commit (branch `phase-a-safety`)
- **Intent:** the user asked to review, then commit. An independent review of the whole diff is running in parallel.
- **Own review findings, fixed:**
  1. A concurrent duplicate upload on two instances gave a 500; `UniqueViolation` now becomes `UploadRejected` (409).
  2. A parser-version change made a visitor's request re-parse every stored PDF (about 4 min, over the 300 s limit). `load_documents(reparse_stale=False)` now serves the stored parse and logs a warning; `scripts/seed_database.py` re-parses.
  3. With no seeded embeddings, a visitor's request embedded every chunk inline. The shared store now embeds inline only up to `CONTRACTLENS_INLINE_EMBED_MAX` (600) missing chunks, else uses LSA and asks for the seed script.
  4. `CREATE TABLE IF NOT EXISTS` race between cold instances: retried once.
  5. A cold start downloaded about 17 MB of vectors twice; `EmbeddingCache.known()` now lets `missing_count` fetch keys only.
- **Files:** `~ src/storage/{base,file_store,postgres_store}.py`, `~ src/api/server.py`, `~ src/retrieval/neural_dense.py`, `~ scripts/seed_database.py`, `~ tests/test_postgres_store.py` (asserts `known()`).
- **[RAN]** `test_postgres_store.py` on PGlite: 4 passed (7.2 s); API, OCR and retrieval modules: 54 passed (9.4 s).
- **Independent review** (a separate reviewer on the whole diff; 7 findings plus 4 smaller ones). Each was checked against the code; all fixed:
  1. The verifier truncated decimals (`_quantities("1.5%") == _quantities("1%")`, reproduced). It now keeps exact values (`_num_key`, Decimal normalized); test added.
  2. and 3. Version bookkeeping after an own change could swallow another instance's change, and a reload could race an upload (duplicate obligations). New `_corpus_change()`: changes hold `_sync_lock` and `state.lock`; the version is recorded only if `store.last_bumped == before + own bumps` (`_bump ... RETURNING`).
  4. Anonymous rate limiting behind Vercel used the proxy IP. `_client_ip` now reads `x-vercel-forwarded-for` only when `VERCEL=1` (Vercel overwrites it, per Vercel docs), else only `CONTRACTLENS_CLIENT_IP_HEADER`; test added.
  5. A failed load was retried on every request. It now backs off for `CONTRACTLENS_LOAD_RETRY_SECONDS` (15).
  6. Rolling back a failed upload permanently deleted a revived, cleared upload. `StoredDocument.revived` and `undo_add()` now hide it again; the rollback passes `keep_texts`; Postgres test added.
  7. Concurrent duplicate gave a 500: already fixed above.
  - Smaller items:
    - `vercel.json` now rewrites `/metrics`, `/docs`, `/redoc` and `/openapi.json` to the API.
    - OCR skips pages with a text layer (≥50 chars) and stops after `CONTRACTLENS_OCR_BUDGET_SECONDS` (240); test added.
    - A Postgres-stored doc keeps its original filename.
- **[RAN]** full `pytest -q`: **329 passed, 4 skipped** (49.6 s); `test_postgres_store.py` on PGlite: 4 passed (5.6 s).
- **Decision:** the user approved "Review, then commit". Committed `0060cb9` and pushed to `origin/phase-a-safety` at the user's request; not merged, no PR opened.

### S-2026-12-18d — Vercel and Neon redesign (done locally; same branch, uncommitted, not deployed)
- **Intent:** the user confirmed a non-commercial portfolio; everything must use free services: Vercel (frontend and API), Neon (database), a free OCR API.
- **Findings (sources in chat):**
  - Vercel Functions reject request bodies over 4.5 MB, so PDFs go from the browser straight to Blob; the token helper `handleUpload` exists only in the JS SDK.
  - OCR.space free key: 25k requests/month, 1 MB and 3 pages per PDF. Plan: send one page image per request.
  - NVIDIA build.nvidia.com: free and rate-limited (about 40 RPM), no credits; its dedicated OCR endpoints are retired or unclear, so the vision-language chat model is the alternative OCR path. These numbers come from third-party sources [UNVERIFIED].
- **Measured** (`scratchpad/timing.py`, 18 docs from the parse cache):
  - load 0.57 s; intelligence 0.66; obligations 1.0; chunking 0.3 (2,114 chunks); BM25 0.27; graph 0.1; risk 0.64; catalog 1.0; total about 4.6 s.
  - Canonical JSON 21.5 MB, 1.2 MB gzipped.
  - Decision: store gzipped canonical docs and embeddings in Postgres and rebuild the in-memory snapshot per instance (about 5 s). pgvector is not needed at this size.
- **Local Postgres for tests:** Docker daemon off (not started, to save RAM); `pgserver` has no Windows wheel; `py-pglite` fails on Windows (npm.cmd) and was uninstalled. Working: `@electric-sql/pglite-socket` `pglite-server --run ... --exit-after-run` (npm, in scratchpad). `psycopg[binary]` was added to the venv.
- **Progress (recorded per step):**
  1. `+ src/storage/`:
     - `base.py`: `CorpusStore`, `EmbeddingCache`, `StoredDocument`, `UploadRejected`.
     - `file_store.py`: the existing disk behaviour.
     - `postgres_store.py`: tables `cl_documents` (gzipped canonical JSON), `cl_meta` (corpus_version), `cl_embeddings` and `cl_rate`; short connections with `prepare_threshold=None` for Neon's pooler.
     - `blobs.py`: Vercel Blob through the `vercel-blob` 0.6.5 sync SDK, or a local folder.
     - `__init__.py`: `get_store()` chooses by `DATABASE_URL`/`POSTGRES_URL`.
  2. `+ src/ingestion/ocr.py`: OCR.space (free key) or NVIDIA vision chat. Pages are rendered to JPEGs under 950 KB, and the OCR'd lines are written back as an invisible text layer, then parsed normally.
     - **[RAN]** a fake provider on a scanned PDF gave 3 blocks with correct bboxes, governing law "Delaware" and payment 30.
     - **[RAN]** a live OCR.space call (public demo key, synthetic page) returned exact text with positions.
  3. `~ src/api/corpus_store.py`: `parse_pdf` (OCR fallback), `CorpusIngestor.analyze`, `write_cache`, `text_density`; `UploadRejected` moved to `src/storage/base.py`.
  4. `~ src/retrieval/neural_dense.py`: `embedding_key()`, and a pluggable `store_cache` that only loads and saves the needed keys.
  5. `~ src/api/server.py`:
     - Loads from `get_store()`; `CorpusState.sources` now holds `StoredDocument`.
     - Shared store: no background threads, and `_corpus_dependency` lazily loads and reloads when `cl_meta.corpus_version` changes, checked at most every `CONTRACTLENS_VERSION_CHECK_SECONDS` (3).
     - Upload, delete, clear and restore go through the store; `CONTRACTLENS_MAX_UPLOAD_MB` (default 25; 4 on Vercel); scanned PDFs are OCR'd.
  6. `~ src/api/auth.py`: `_rate_allowed` uses Postgres counters (`cl_rate`) when the store is shared.
  7. `~ tests`:
     - `test_contract_upload.py` reads `sd.filename`.
     - `test_production_hardening.py` scanned-PDF test pins `OCR_PROVIDER=none` and has a new message.
     - `+ test_postgres_store.py` (4 tests; skipped without `CONTRACTLENS_TEST_DATABASE_URL`).
  8. **[RAN]** API test modules on the file store: 42 passed; `test_postgres_store.py` on PGlite: **4 passed** (3.2 s).
  9. Deployment:
     - `+ api/index.py` (Vercel Python Function), `+ .python-version` (3.12).
     - `~ vercel.json`, now one project: Vite build to `frontend/dist`; `api/index.py` maxDuration 300 with excludeFiles; rewrites `/api/*` and `/healthz`; CSP `connect-src 'self'`. Vercel "Services" was not used because it is in beta.
     - `~ requirements.txt` adds `psycopg[binary]==3.3.10` and `vercel-blob==0.6.5`.
     - `~ frontend/src/config/api.js`: production `API_BASE` defaults to same origin.
     - `~ ContractUploadZone.jsx`: one request per file, size check via `VITE_MAX_UPLOAD_MB`.
     - `parse_pdf` skips the disk cache with a shared store.
  10. `+ scripts/seed_database.py`, **[RAN]** on PGlite with local Blob:
      - 18 added in 2 s; re-run gave 0 added / 18 skipped.
      - A fresh API instance answered its first request in 4.3 s; portfolio 13 ms; a query returned 200.
  11. Docs and config:
      - `+ docs/DEPLOY_VERCEL.md`.
      - `~ README.md` (Deploy, Operate, layout).
      - `~ .env.example` (storage, OCR).
      - `~ .gitignore` (`Data/blob/`, `.vercel/`).
      - `~ ci.yml` adds a `postgres-store` job (postgres:16 service).
  12. **[RAN]** frontend: lint exit 0 (warnings only, none in changed files); vitest 7 passed; build OK (321.82 kB JS).
  13. `+ tests/test_ocr.py` (5 passed): fake provider; checks positions, text without boxes, rejection, page limit, provider choice.
      - **[RAN]** full `pytest -q`: **326 passed, 4 skipped** (the Postgres tests; 321 before this step); pip-audit with the new dependencies: no known vulnerabilities.
  14. Docs: `AUDIT_FINDINGS.md` fix status for 3 and 4 is now "Partly".
- **Problems:**
  - The Windows install of `py-pglite` needs `npm.cmd`.
  - The file store's duplicate check first hashed every PDF on disk rather than only the loaded ones (test failure, 409); it now tracks active hashes.
  - An old test expected the "requires OCR" wording.
- **Not verified:**
  - A real Vercel deployment: bundle size, cold start, Blob private access, Neon pooler with `prepare_threshold=None`.
  - The NVIDIA vision OCR path; it has no live test because there is no key.
- **Next:** the user reviews, commits, then deploys per `docs/DEPLOY_VERCEL.md`.

### S-2026-12-18c — Phase C hosting decision
- **Intent:** pick the Phase C stack; the user wants free hosting, everything on Vercel.
- **Results:**
  - Vercel limits from the official docs (vercel.com/docs/functions/limitations, /docs/plans/hobby): Hobby functions max 300 s, 2 GB, 1 vCPU; Python bundle ≤ 500 MB; 4 Active-CPU-hours and 1 M invocations a month; no paid overage on Hobby (a feature pauses for 30 days); Hobby is non-commercial only.
  - Blob 1 GB and Neon free storage of 0.5–1 GB come from third-party sources [UNVERIFIED].
  - Local measurement: runtime libraries about 280 MB (SciPy 128 MB, scikit-learn 41 MB, NumPy 52 MB, PyMuPDF 53 MB); `Data/cache` 41.3 MB; `Data/raw` 16.7 MB.
- **Decisions:** hosting is Vercel only, free tier (user). The current in-memory, background-thread design cannot run on serverless functions, so state moves to Postgres and Blob first.
- **Next:** user confirmation, then the stateless redesign.

### S-2026-12-18b — Phase B correctness fixes (same branch, not committed; user: commit once all fixes are done)
- **Progress (recorded per step):**
  1. Corpus-specific logic removed:
     - Amendment links: `~ src/graph/builder.py` links amendments through `CompositeAmendmentResolver` (the hardcoded `contract_doc_03` is gone). **[RAN]** on the 18 PDFs, the only link is doc_02 → doc_03 (score 0.97 vs 0.50); the JPMorgan and Karman amendments stay unlinked because their parents are not in the corpus.
     - `~ src/catalog/catalog.py`:
       - Fixed the filename regex that deleted p, d and f.
       - The recital check reads agreement names from the text instead of two hardcoded titles.
       - The date check uses real dates.
       - Amendment detection is shared and treats "Amended and Restated" as a base agreement (`+ is_amendment_document` in `src/catalog/doc_resolver.py`).
     - `+ src/temporal/dates.py` `parse_contract_date` (complete dates only).
     - `~ src/agent/planner.py`: no "E*TRADE" default party; search runs when no party or term is named.
     - `~ src/agent/router.py`: no default "30" payment term; a term is "Net N" or "N days".
     - `~ src/graph/query.py`: "30" no longer matches "300".
     - `~ src/temporal/amendment_engine.py`:
       - The section-number `IMPACT_DICTIONARY` is replaced by `describe_impact`.
       - Section references are boundary-matched ("Section 3" no longer matches 30 or 13.1).
       - Added coverage is no longer marked superseded.
       - The recital lookup is generic.
     - `~ src/agent/understanding.py`: the test hook's `"02" in did` amendment guess was removed.
     - Frontend: `~ CanonicalViewer.jsx` (amendment test no longer matches "access"), `~ AmendmentsView.jsx` (corpus-named button), `~ AgentStatus.jsx`.
     - Comments and the planner prompt now use neutral names.
     - Tests: `+ tests/test_no_corpus_specifics.py` (a guard against corpus names and doc-id literals in `src/` and `frontend/src`); `~ tests/test_knowledge_graph.py`, `~ tests/test_graph_reasoning.py` and `~ tests/test_agent_routing.py` updated to give the resolver real evidence (shared parties, declared amendment). Affected suites: 62 passed.
  2. Dates and deadlines:
     - `~ src/temporal/engine.py`:
       - Word numbers ("one hundred twenty (120)") are parsed.
       - Months and years use the calendar (no ×30).
       - "prior to" or "before" subtracts.
       - Business days skip weekends (public holidays are not known).
       - Recurrence needs a frequency word ("within 12 months" is a deadline).
       - A recurring clause keeps its deadline.
       - Fixed dates use `parse_contract_date`.
     - `~ src/models/obligation.py`: added `offset_direction` and `business_days`.
     - `~ src/ingestion/extractor.py`: effective and expiration dates are normalised to ISO (the raw text stays in `raw_value`).
     - `~ src/portfolio/aggregator.py`: `upcoming_milestones` covers today to 180 days, soonest first, with `due_date`, `days_until` and `as_of`. `~ server.py` recomputes the cached portfolio when the UTC day changes.
     - `+ tests/test_phase_b_correctness.py`; `~ tests/test_intelligence_extraction.py` now expects ISO dates. 35 passed.
  3. Extraction, risk and obligations:
     - `~ src/ingestion/extractor.py`:
       - Governing-law names must be capitalised ("Delaware", not "Delaware without"; "England and Wales" allowed).
       - Payment terms: "Net 30" without "days", any number word, and cure, notice and termination sentences are skipped.
       - Termination "Convenience" is judged per sentence.
       - Amendment facts only in amendment documents, with broader wording (amended to read, deleted and replaced, amended and restated, amended by adding; Section, Article, Paragraph, Clause).
     - `~ src/ingestion/reconstructor.py`: the header filter matches EDGAR tags, print timestamps and bare "Exhibit N" only (it used to drop "AMENDMENT" and "PAYMENT" titles). `PARSER_CACHE_VERSION` "1"→"2", so the parse cache is rebuilt.
     - `~ src/risk/detector.py` was rewritten to read clause text with number-aware matching:
       - Auto-renewal notice is taken as a number.
       - Payment window under 30 days ("Net 150" no longer matches "Net 15").
       - Late interest of 1.5 %/month or 18 %/year or more, in a late/overdue sentence.
       - Cure period under 15 days, counted as numbers ("21 days" no longer matches "1 day").
       - Asymmetric termination fires when exactly one named party may terminate for convenience and no mutual right exists.
     - `~ src/ingestion/obligation_extractor.py`: the actor is matched in the sentence subject on whole words; the counterparty is set only when there are exactly 2 parties; offsets are real positions within the block.
     - `~ src/temporal/lifecycle.py`: no more "shall shall".
     - Tests: 9 more in `tests/test_phase_b_correctness.py` (38 passed).
     - Parse cache rebuilt for parser v2: `Data/cache/*_v2.json`, 18 docs in 237.0 s (command output; gitignored).
  4. Verifier, planner and prompts:
     - `~ src/rag/verifier.py` adds new checks before word overlap:
       - Quantities with units ("30 days" or "thirty (30) days" must appear with their unit).
       - Party check: if the matching clause names a different actor, the claim is CONTRADICTED; mutual clauses ("each party") are exempt.
       - Polarity check ("not" mismatch is CONTRADICTED).
     - `decide_grounding_status(cited_text=...)`: a quantity in the answer prose that no cited clause contains caps the answer at PARTIALLY_SUPPORTED (callers in `~ src/agent/tools.py` and `~ src/rag/pipeline.py`).
     - `~ src/agent/llm_planner.py`: the prompt is generated from `PLANNER_TOOLS` in `~ src/agent/tools.py`, each call is validated against its argument model and `GRAPH_QUERY_TYPES`, `top_k` ≤ 10, and the question is wrapped in `<question>` tags.
     - `~ src/rag/prompts.py`: contract text cannot close `<UNTRUSTED_DOCUMENT_CONTENT>` or forge `[E#]` headers; filenames and titles are kept to one line; truncated clauses are marked.
     - `~ src/agent/tools.py`: document references match exactly (`_same_document`); compare-tool None guard.
     - `~ src/agent/executor.py`: tool failures are reported in `metadata.tool_failures`.
     - Tests: 6 verifier tests and 4 planner/prompt tests in `tests/test_phase_b_correctness.py`. Verifier suites: 95 passed. Full suite: running.
  5. Thread safety (done; test: `tests/test_agent_execution.py::test_concurrent_queries_do_not_share_per_request_state`, 16 queries on 8 threads):
     - `~ src/agent/agent.py`: per-request copy of the context (the catalog is no longer written onto the shared agent).
     - `~ src/api/server.py`: rebuild works on snapshots of the corpus collections, and the agent gets its own copies.
     - `~ src/retrieval/neural_dense.py`: chunks and matrix are published together, retrieve reads one snapshot, and the query cache is locked (evicts the oldest entry instead of clearing).
     - Also fixed: the auto-renewal check now reads the extracted renewal text as well as its block; the per-request context copy works for non-pydantic contexts.
  6. Metrics code and frontend tests:
     - `~ src/retrieval/evaluation.py`: `unanswerable_safe_rate` is None (was hardcoded 1.0) and the failure type is "gold_evidence_not_retrieved". `~ src/retrieval/__init__.py` no longer imports the evaluation module. **[RAN]** `src.api.server` imports with any `experiments` import blocked.
     - Frontend:
       - `+ src/features/chat/renderMarkdown.jsx` (moved out of ChatView).
       - `+ src/services/sse.js` (SSE parser: CRLF, multi-line data, flush); `~ App.jsx` uses it.
       - `+ src/__tests__/` with 7 Vitest tests, all passing (XSS payloads render as text; SSE framing).
       - `package.json` gets a `test` script and dev dependencies vitest 5.1.2, @testing-library/react 16.3.3, jsdom 31.3.0.
       - Removed unused `src/services/api.js`, `src/assets/{react.svg,vite.svg,hero.png}` and `public/icons.svg`; `~ frontend/README.md` replaced the Vite template.
       - CI runs `npm test`.
     - Fixed 2 regressions found by the full run (318 passed, 2 failed before the fixes).
  7. Full check:
     - Backend: `pytest -q` gives 321 passed in 490 s (command output).
     - Frontend: `npm test` 7 passed; lint has 0 errors; the build is OK (321.65 kB JS).
     - **[RAN] live check** with the real API in offline mode plus the Vite UI in the in-app browser:
       - A PDF whose clause contains `<img src=x onerror=...>` was uploaded and asked about. The payload showed as text, no element was created, and the page title stayed unchanged, both live and after a reload of the saved chat (the stored-XSS path).
       - The answer was labelled "Quoted from contract · relevance not checked".
       - API responses carry the CSP header.
       - DELETE removed the PDF and its parse cache from the uploads volume.
     - The temporary `.env`, `launch.json` and test uploads were removed; both servers were stopped.
- **Not verified:**
  - No live LLM (no NVIDIA key); the verifier was tested with unit cases only, not on real model output.
  - The Vercel CSP was not tried on a deployment.
  - Accuracy on unseen contracts is still unmeasured: an external labelled set such as CUAD needs a download the user should approve.
- **Decisions:**
  - The `action` text keeps its modal ("shall ..."); `lifecycle.py` no longer adds a second one.
  - Unverified LLM answers are withheld (Phase A).
  - Milestones are computed in UTC.
- **Next:** the user reviews, then one commit for Phases A and B. Phase C (platform) needs the user's choices: database, login provider, hosting, an OCR service, and whether to download CUAD.

### S-2026-12-18 — Phase A safety and honesty fixes (branch `phase-a-safety`, not committed)
- **Intent:** carry out Phase A from `docs/AUDIT_FINDINGS.md` §4.
- **Progress (recorded per step):**
  1. XSS fixed: `~ frontend/src/features/chat/ChatView.jsx` now builds bold and italic as React elements (`renderInline`) and has no `dangerouslySetInnerHTML`. `~ vercel.json` adds a CSP, HSTS and other headers; `npm ci`; the build fails if `VITE_API_BASE` is unset; asset 404s are no longer rewritten. `~ src/api/auth.py` adds an API CSP (except on /docs and /redoc) and HSTS over https.
  2. Honest labels:
     - `~ src/agent/executor.py`: LLM answers that are UNSUPPORTED or CONTRADICTED are withheld. New `metadata.verified` (true only when an LLM answered and every claim was checked) and `metadata.answer_withheld`. The compare table is marked unverified.
     - `~ src/api/server.py`: the stream status reports the real outcome.
     - Frontend: `~ App.jsx` handles the SSE `error` event and a stream that ends early, and persists `answer_mode` and `verified`. `~ ChatView.jsx` shows "Verified" only when `verified` is true. `~ AgentStatus.jsx`.
     - `+ tests/test_phase_a_safety.py`: 6 passed.
  3. Exposure:
     - `~ .env.example` now defaults to `CONTRACTLENS_ANON_ROLE=viewer` (admin only for local development).
     - `~ src/api/server.py`: `/metrics` and `/api/ops/summary` need admin. `/api/health` shows exception text, model names and config only to admin callers; others get status, generic problems and the document count. `~ docs/OPERATIONS.md` documents this.
     - Tests: 12 in `tests/test_phase_a_safety.py`; with the auth suites, 41 passed.
  4. Uploads and delete:
     - `~ src/api/server.py`: uploads are validated in memory before anything is written, the duplicate check runs under the lock, at most `CONTRACTLENS_MAX_UPLOAD_FILES` (10) files per request, and rejected PDFs (OCR needed, encrypted, unreadable, over `CONTRACTLENS_MAX_UPLOAD_PAGES` (500) pages) return 422.
     - Deleting an upload now removes its parse cache and embedding vectors (`~ src/api/corpus_store.py` `check_pdf_limits`, `purge_derived_data`; `~ src/retrieval/neural_dense.py` `forget`).
     - Tests: 14 passed in `tests/test_phase_a_safety.py`.
  5. Dependencies:
     - `~ requirements.txt`: python-multipart 0.0.22→0.0.36, python-dotenv 1.1.0→1.2.4, **orjson removed**. Every orjson release up to 3.13.0 (the latest) is affected by PYSEC-2026-4406, per pip-audit `--desc`; `server.py` now uses stdlib `json` via `_json_bytes` / `_json_response`.
     - `~ requirements-dev.txt`: `tokenizers<1.0` (flashrank 0.2.10 calls `enable_truncation`, removed in 1.0) and `pip-audit`.
     - pip-audit: "No known vulnerabilities found". Reranker, API, portfolio and durability tests: 42 passed.
     - `~ .github/workflows/ci.yml`: pip-audit, `npm audit --omit=dev --audit-level=high` and `npm run lint` steps added.
  6. Docs:
     - `~ README.md`: the risk-signal list now matches the code; it explains `metadata.verified`, withholding and the limits of the verifier; local dev needs `ANON_ROLE=admin` to upload; admin-only endpoints and upload limits; limits of the evaluation gate.
     - `~ src/risk/detector.py` docstring: uncapped liability and version drift are not implemented, and asymmetric termination does not fire.
     - Accuracy notices added to `~ docs/agent-context/STATUS.md`, `~ experiments/rag/README.md` and `~ experiments/adversarial/README.md`.
     - Correction: EVALUATION.md's "9 contracts / 353 pages" is right (the chunking run used 9 contracts); the audit report was fixed.
  7. Full check: `pytest -q` gives 270 passed in 125 s (command output); frontend lint and build OK.
- **Not verified:** the new chat renderer and the SSE error handling were not tried in a browser; the frontend has no test runner. The Vercel CSP was not tested on a real deployment.
- **Decisions:** orjson was removed, not upgraded, because no fixed release exists. Unverified LLM answers are withheld, not shown with a warning.
- **Next:** the user reviews the branch; then Phase B (§2).

### S-2026-12-17 — Deep audit
- **Intent:** clone the repo and find everything wrong: red flags, improvements, and the path to production grade.
- **Changes:**
  - `+ docs/PROJECT_CHRONICLE.md` and `+ docs/AUDIT_FINDINGS.md`
  - Local, untracked: `.venv/`, `Data/cache/`, `frontend/node_modules`, `frontend/dist`
- **Results:**
  - Parse cache: 18 docs in 301.6 s.
  - Frontend: build OK, a single 320 kB JS chunk (91.6 kB gzip); oxlint 0 errors, 13 warnings; `npm audit --omit=dev` 0 vulnerabilities.
  - pytest: 254 passed, 2 failed (FlashRank `enable_truncation` AttributeError), 211 s (command output).
  - pip-audit: advisories for python-multipart 0.0.22, orjson 3.11.9, python-dotenv 1.1.0 (command output).
- **Decisions:** none. The audit only, no code changes.
- **Next:** the user picks the fix order from §2.

## 14. Glossary
| Term | Meaning |
| :--- | :--- |
| NIM | NVIDIA Inference Microservices (hosted LLM and embedding API) |
| RRF | Reciprocal Rank Fusion of BM25 and dense rankings |
| LSA | Latent Semantic Analysis (TruncatedSVD on TF-IDF), the offline dense retriever |
