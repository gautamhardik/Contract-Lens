# Chronicle archive — session log entries moved out of §13 (verbatim)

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

### S-2026-12-21e — Scale measurement (read-only)
- **Intent:** user asked whether the system only works for 18 documents.
- **Measured now (local API, file storage):** 18 contracts, 797 pages (3–176 per contract), 1,520 chunks; embeddings 1,520 × 2048 float32 = 12.1 MB (`Data/cache/*.npz`); parsed JSON 21.7 MB (`Data/cache/*_v2.json`); PDFs 17.5 MB; API process 342 MB RAM (Win32_Process working set, includes libraries); corpus load 5.95 s (`/api/health`).
- **Hard limits in code:** 500 pages per upload (`CONTRACTLENS_MAX_UPLOAD_PAGES`), 40 OCR pages (`CONTRACTLENS_MAX_OCR_PAGES`), 4 MB per file on Vercel. No limit on contract count.
- **Linear extrapolation [UNVERIFIED, estimates only]:** about 42 KB stored per page → Neon's ~0.5 GB fills at roughly 10,000 pages (~250 average contracts); RAM ~0.2 MB per page → 2 GB function at roughly 9,000 pages; cold-start load ~7.5 ms per page → ~75 s per new instance at 10,000 pages.
- **Files:** none changed besides this chronicle.
- **Decision (user, 2026-12-21):** no need to scale; the current in-memory design stays. pgvector and indexed search are not planned.

### S-2026-12-21d — App restarted; backend open-issues review
- **Intent:** user asked to start the app again (both dev servers had been stopped by the desktop app), then asked what is still wrong in the backend.
- **Done:** API (:8000) and web (:5173) restarted from the local launch config; landing page reported "18 contracts · 797 pages", so the frontend reached the API.
- **Files:** `~` `Data/cache/embeddings_nvidia_nemotron-3.5-embed-1b.npz`, rewritten by the API server at startup (git-ignored via `.gitignore:26`; no code changed).
- **Backend review (read-only, from `docs/AUDIT_FINDINGS.md` and current code):** open items, in the order recommended to the user:
  1. Vercel deploy untested: bundle size (~310 MB estimate [UNVERIFIED]), cold-start index rebuild, upload parsing/OCR inside the request vs the 300 s limit, Neon/Blob free limits.
  2. No accuracy measurement on unseen contracts (e.g. CUAD).
  3. Verifier has no entailment check (LLM judge or NLI).
  4. `src/rag/nvidia_provider.py`: fixed back-off (`min(4, attempt)` s), no Retry-After, no jitter, no total deadline, no circuit breaker.
  5. No tenancy or login; one shared corpus; chats unencrypted in localStorage.
  6. O(N) retrieval and per-query catalog snapshot (`server.py` `build_catalog_snapshot`): fine at 18 docs, not at hundreds.
  7. Repo hygiene: bundled PDFs, committed model cache, no LICENSE, local paths in experiment scripts.
- **Next:** user chooses which to tackle first (suggested: Vercel dry run, then LLM resilience, then evaluation).

### S-2026-12-21c — Frontend redesign ("the Lens"), branch `ui-redesign`, uncommitted
- **Intent:** user asked for a complete UI redesign: modern, premium, animated, with 3D and smooth scrolling. Backend untouched.
- **Design:** dark-first ink background with violet-to-cyan brand light; amber is used only for evidence and citations; light theme kept. Fonts: Instrument Serif, Geist, Geist Mono (Google Fonts, allowed by the CSP).
- **Structure:** landing page (3D hero, how it works, features, live numbers from `/api/portfolio`, CTA) → workspace with icon rail, top bar, Ctrl+K command palette, chat, evidence panel, documents reader, portfolio (Overview / Risks / Contracts tabs).
- **New dependencies (borrowed):** `three` 0.188.0, `@react-three/fiber` 9.8.2, `motion` 15.0.3, `lenis` 1.3.32. `npm audit --omit=dev`: 0 vulnerabilities (command output, this session). The 3D scene is our own code on top of them; lighting is generated in code (RoomEnvironment), no external assets, so the CSP is unchanged.
- **Files:**
  - `+` `frontend/src/design/{base,landing,workspace}.css`, `features/landing/{Landing,LensScene}.jsx`, `features/viewer/DocumentsView.jsx`, `components/layout/{Rail,Topbar,CommandPalette}.jsx`, `components/common/ConfirmDialog.jsx`, `components/amendments/AmendmentDiff.jsx`, `lib/ui.jsx`
  - `~` `App.jsx`, `index.css`, `index.html`, `public/favicon.svg`, `design/tokens.css`, `ChatView.jsx`, `Composer.jsx`, `ContractUploadZone.jsx`, `AgentStatus.jsx`, `AgentTraceTimeline.jsx`, `Citation.jsx`, `EvidencePanel.jsx`, `CanonicalViewer.jsx`, `PortfolioView.jsx`, `ErrorBoundary.jsx`, `renderMarkdown.jsx` (inline styles moved to CSS; `##` headings now rendered), `AmendmentIntelligenceCard.jsx`, `package.json`, `package-lock.json`
  - `-` `App.css`, `SuggestionChips.jsx`, `AmbientField.jsx`, `AmendmentsView.jsx`, `RisksView.jsx`, `ContractsRegistryView.jsx` (risks and the registry are now tabs in Portfolio; amendments are the reader's "Compare versions")
- **Old UI defects removed in the rewrite:** portfolio bars divided by a hardcoded 18; a registry check on the filename containing "access"; an unconditional "Full Force & Effect Confirmed" badge; `window.confirm` dialogs.
- **Results (command output, this session):** `npm test` 7 passed; `npm run lint` exit 0 (warnings only); `vite build` OK. Bundle: main JS 415 kB (131 kB gzip), CSS 59 kB, 3D scene in its own lazy chunk of 939 kB (249 kB gzip) loaded only by the landing page.
- **Checked by eye in the in-app browser:** landing (dark, light, 375 px wide), chat with a live LLM answer and citation, evidence panel, open-in-document highlight, documents, portfolio overview and risks, command palette.
- **Not checked:** animation smoothness (the browser pane ran in the background at about 2 frames per second); real phones; Safari and Firefox; the upload flow, compare-versions screen and delete dialogs in the new UI; Lighthouse or load time on a slow connection; the Vercel build.
- **Known weak spot:** in the light theme the glass lens looks close to a flat white disc.
- **Decisions:** no drei (kept the 3D bundle smaller); evidence panel opens automatically only on screens wider than 1100 px.
- **Next:** user reviews the design; then commit on `ui-redesign` when asked.

### S-2026-12-21b — App started locally with the live LLM
- **Running locally** (in-app browser preview, launch config the local launch config outside the repo):
  - API `uvicorn src.api.server:app` on :8000 with `CONTRACTLENS_ANON_ROLE=admin` (local only);
  - frontend Vite on :5173.
- `+ .env` (git-ignored) holds the user's NVIDIA key. The key value is never recorded here. `LLM_PROVIDER=none` was removed from the launch config.
- **[RAN]** `/api/health`: `healthy`, 18 documents, LLM `live` (model available), dense retrieval `lsa (neural embeddings warming up)`.
- **Open:**
  - The GitHub secret `NVIDIA_API_KEY` is for the user to set (`gh secret set NVIDIA_API_KEY`).
  - The key was shared in chat; advised the user to rotate it.
  - Both servers were left running at the user's request ("Start the app").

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
