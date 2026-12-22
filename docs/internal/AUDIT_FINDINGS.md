# ContractLens — Deep Audit Findings

Audited commit `90a1422` (main, 36 commits) on 2026-12-17/18. File:line references are to that commit.
Items marked **[RAN]** were reproduced by running code. The rest were read in the source and cross-checked.


## Fix status (2026-12-19, branch `phase-a-safety`, not yet committed)

| Finding | Status |
|---|---|
| 1.1 XSS | **Fixed**: React-element renderer, CSP. Checked live with an `<img onerror>` contract, including the reload of saved chat |
| 1.2 Verification | **Improved**: unverified LLM answers withheld; `metadata.verified`; party, polarity and quantity checks; answer-prose quantity check; honest stream status and labels. An entailment model or LLM judge is still open |
| 1.3 Corpus hardcoding | **Fixed** for every case listed; CI guard `tests/test_no_corpus_specifics.py` |
| 1.4 Invalid metrics | **Labelled** in README, STATUS and experiment READMEs; hardcoded `unans_safe_rate` removed. A new external evaluation is still open |
| 1.5 Concurrency | **Fixed**: per-request context, snapshot rebuilds, atomic retriever swap; 8-thread test |
| 1.6 Dates and extraction | **Fixed**: ISO dates, calendar math, business days, direction, governing law, header filter, payment terms, risk rules, obligation actors, amendment facts |
| 1.7 Planner | **Fixed**: spec generated from the tool table, arguments validated, `top_k` capped, tool failures reported |
| 1.8 Security and privacy | **Fixed**: ANON_ROLE default, admin-only metrics and ops summary, redacted health, upload orphans, page and file limits, true delete, prompt delimiter escaping. Login UX and storing chats unencrypted in localStorage are still open |
| 1.9 Hygiene | **Partly**: dead frontend files removed; `src` no longer imports `experiments/`. The bundled PDFs, committed model cache, LICENSE and hardcoded local paths in experiment scripts are still open |
| 0 Dependencies | **Fixed**: pip-audit clean (orjson removed: no fixed release); reranker tests pass; audits, lint and frontend tests in CI |
| 2 UX bugs | **Partly**: SSE error and early-end handling, label persistence. AbortController, confirm-on-clear and accessibility are still open |
| 3, 4 Phase C | **Partly** (owner chose free hosting: Vercel + Neon + Blob): shared storage `src/storage/` (Postgres + Blob, or local files); instances reload on corpus-version change; ingestion with free OCR inside the upload request; embeddings and rate limits in Postgres; Postgres tests in CI. See `docs/DEPLOY_VERCEL.md`. Not deployed yet. Still open: tenancy/SSO, LLM resilience (circuit breaker, Retry-After), tracing |

---

## 0. Measured baseline

| Check | Command | Result |
|---|---|---|
| Parse corpus (cold) | `python scripts/build_parse_cache.py` | 18 docs, **301.6 s** |
| Backend tests | `pytest -q` (Python 3.13, Windows) | **254 passed, 2 failed** in 211 s. Both failures are FlashRank: `AttributeError: 'tokenizers.Tokenizer' object has no attribute 'enable_truncation'` (`flashrank==0.2.10` with an unpinned `tokenizers`) |
| Python dependency CVEs | `pip-audit -r requirements.txt` | `python-multipart 0.0.22` (5 advisories, fixed ≥0.0.31), `orjson 3.11.9` (3), `python-dotenv 1.1.0` (1, fixed 1.2.2) |
| Frontend build | `npm ci && npm run build` | OK. One JS chunk of 320 kB (91.6 kB gzip), no code splitting |
| Frontend lint | `npm run lint` (oxlint, 2 rules enabled) | 0 errors, 13 warnings (unused vars, set-state-in-effect, exhaustive-deps) |
| Frontend CVEs | `npm audit --omit=dev` | 0 |
| Frontend tests | — | **None exist** |
| Tests tied to corpus | grep for `doc_0N`, E*TRADE, Foxconn, Sabre | 25 of 36 test files |

---

## 1. Red flags (fix before anyone relies on the output)

### 1.1 Stored XSS in the chat renderer — CRITICAL
`frontend/src/features/chat/ChatView.jsx:71, :98, :119`: the answer text, table cells and list items go into `dangerouslySetInnerHTML`. The only transform is a `**`/`*` regex.
- **How it can be exploited:** offline and fallback answers quote contract text verbatim, and LLM answers can be steered by text inside a contract. An uploaded PDF containing `<img src=x onerror=…>` runs script on the app origin.
- **What it can reach:** the API key in sessionStorage (`config/api.js:14-20`) and the chat history in localStorage (`App.jsx:83-103`).
- **Why it persists:** chat history is saved and re-rendered on the next load, so the attack is stored.
- **Fix:** render with `react-markdown` + `rehype-sanitize`, or escape before formatting. Add a CSP.

### 1.2 Answer verification does not verify the answer — CRITICAL
- `src/rag/verifier.py` checks only the `claims[]` list that the same LLM writes. The `answer_text` shown to the user is never checked.
- A claim counts as SUPPORTED at **60 % overlap of 6-character word stems** (`verifier.py:186`), with no subject, party or polarity check. "Customer must pay within 30 days" passes against "Supplier shall pay within 30 days".
- The numeric check passes if the number appears anywhere in the evidence. The negation check applies only to the word "renew", and `evidence_has_neg` is computed but never used.
- Unverified and contradicted answers are still returned with their full prose (`agent/executor.py:282-289`).
- **Circular evidence:** `executor.py:176-232` turns extractor output into synthetic "evidence" spans (e.g. `"entity: prop = value"`, or a placeholder like `"Contractual obligation … in <file>"`). Claims are then verified against text the system generated, so an extraction error becomes "supported".
- **Compare path:** it is labelled SUPPORTED whenever any citation exists (`executor.py:162`), with no LLM and no verification.
- **Fallback path:** any LLM exception, including a programming bug, silently swaps in a keyword quote extractor (`rag/generator.py:305-308`). That output is labelled `supported` because the quotes are verbatim.
- **Fix:**
  - Verify each answer sentence with entailment, using an NLI model or an LLM judge, plus a party/role check.
  - Count only verbatim source text as evidence.
  - Withhold answers that are not SUPPORTED, or visibly downgrade them.
  - Treat an empty `claims[]` on a factual question as a refusal.

### 1.3 Logic hardcoded to the 18 sample PDFs — CRITICAL for any real use
| Where | What |
|---|---|
| `src/graph/builder.py:352-358` | `if "amendment" in filename and "access" in filename: tgt_nid = "contract_doc_03"`. This is the **only** code that creates an AMENDS edge. The JPMorgan and Karman amendments are never linked, and a new "Access … Amendment" would be linked to whatever doc_03 is. |
| `src/agent/planner.py:95` | `party = route_params.get("party", "E*TRADE")`. A query with no party silently looks up E*TRADE. |
| `src/temporal/amendment_engine.py:26-32` | `IMPACT_DICTIONARY` keyed by section number (`"1.2"`, `"3"`, `"6"`, `"15.4"`) with text written for one contract. Any amendment touching "Section 3" is described as a term change. |
| `src/ingestion/extractor.py:374,385` | Amendment detection matches only exact phrases such as "shall be deleted in its entirety and the following shall be inserted". "Section 5 is hereby amended to read…" gives no change. |
| `src/catalog/doc_resolver.py`, `catalog.py:114-118`, `obligation_extractor.py:145` | Comments and special cases written around Access, E*TRADE, Foxconn, Turtle Beach and HP. |
| `src/agent/router.py:30-105`, `understanding.py:224-269` | About 60 phrase regexes that mirror benchmark questions. A test-fixture hook (`"Amendment.pdf"`, `"02" in did`) ships in the production `analyze_query`. |

`docs/internal/agent-context/STATUS.md` reports a "Zero Hardcoding Eradication" phase. The code above contradicts it.

### 1.4 Published accuracy numbers are not valid evidence — HIGH
| Claim | Why it does not hold |
|---|---|
| RAG 96.97 % grounded, 100 % unanswerable safety | `experiments/rag/run_rag_benchmark.py` uses `FakeLLMProvider` with **canned answers**, and filters retrieval to the **gold document** (`filter_doc_ids=q.target_documents`) |
| Adversarial 100 % citation validity, 93 % safety | "Safe" means no citations or any refusal word appears. "Valid" means the page and bbox exist, not that they support the claim |
| Unanswerable safe rate 100 % | `src/retrieval/evaluation.py:195`: `unans_safe_rate = 1.0  # By definition` |
| "Holdout" set | Same author, same 18 docs, 10 questions. The regexes were tuned on all 18 docs |
| Hybrid retrieval "clear superiority" | 33 answerable questions. BM25 beats Hybrid on R@3 (0.85 vs 0.76) and MRR (0.73 vs 0.66). Hybrid wins R@5 by one question |
| Release gate (≥85 % correct, 100 % refusals) | `scripts/evaluate.py` counts ≥0.6 token overlap as correct and any of ~24 phrases ("there is no"…) as a refusal. No result file is committed |
| Evidence: page accuracy | STATUS reports 100 % validity. The same results file shows containment **0.818** and page accuracy **0.879** |
| Extraction / obligation accuracy | Targets exist in EVALUATION.md (≥90 %, F1 ≥0.85). **No labelled ground truth exists**, so this was never measured |
| README "uncapped liability" risk signal | Not implemented anywhere in `src/` |

The README warns that older `experiments/*` numbers came from a mock LLM, which is good. But STATUS.md and the experiment READMEs still present them as results.

### 1.5 Concurrency bugs in the server — HIGH
- **Shared agent:** one `ContractAgent` serves all requests through `asyncio.to_thread`. It is mutated per request:
  - `agent.py:233` sets `self.context.catalog = catalog`.
  - `retrieval/adaptive.py:251,323` and `neural_dense.py:203-209` store per-query state on the shared retriever.
  - Concurrent questions can read each other's catalog or scope.
- **Dict mutation during queries:** upload and delete change `state.documents` in place (`server.py:615, 707`) while queries iterate over it, which can raise `RuntimeError: dictionary changed size`. `restore` clears everything in place while queries run (`server.py:345`).
- **Background embedding warm-up race:** the warm-up rebuilds indices under `_rebuild_lock` but not `state.lock` (`server.py:190`), so it races with uploads.
- **Non-atomic index swap:** `NvidiaEmbeddingRetriever.index` sets `self.chunks` and only later `self.matrix`. A query in between pairs new chunks with the old matrix, giving wrong chunks or an IndexError.
- **Fix:** build an immutable index snapshot, swap it atomically, and pass per-request context as arguments.

### 1.6 Wrong dates, deadlines and extracted fields — HIGH
- **Dates never normalised:** `extractor.py:159,181` sets `normalized_value = raw_date_str` ("June 1, 2005"). `catalog.py:282` then compares those strings lexicographically to order amendments. **[RAN]** `"October 6, 2005" <= "June 1, 2015"` is False.
- **Month and direction math** (`temporal/engine.py:157`):
  - A month is 30 days. **[RAN]** "12 months" from 2020-01-31 gives 2021-01-25.
  - "30 days prior to" is added, not subtracted.
  - Business days are treated as calendar days.
  - "two (2) years" and "one hundred twenty (120) days" cannot be resolved.
- **Governing law:** `extractor.py:51`, `[A-Z][a-z]+` combined with IGNORECASE. **[RAN]** "State of Delaware without regard…" gives `"Delaware without"`. The committed results show `"Delaware as"`.
- **Header filter** (`reconstructor.py:109`): any top-of-page block containing `"AM"` or `"PM"` is dropped as SEC noise. That includes "AMENDMENT NO. 1" and "PAYMENT".
- **Catalog filename regex** (`catalog.py:262`): `re.sub(r'[\(\)\-\_\.pdf]', …)` deletes every p, d and f. **[RAN]** "Supply" becomes "Su  ly".
- **Risk detector** (`risk/detector.py`):
  - `ASYMMETRIC_TERMINATION` can never fire.
  - The short-cure check matches "21 days" as "1 day".
  - `"net 15"` matches "Net 150".
  - `"late"` matches "calculate".
- **Obligations:**
  - In committed results for doc_03, 68 of 83 obligations are UNSPECIFIED and 72 of 83 have actor "unresolved".
  - The actor is matched by the first word of the party name, so "Access" matches "access to records".
  - Events read "X shall shall pay…".
  - Character offsets are fabricated (0..len) and confidence is hardcoded at 0.90/0.75.
- **Portfolio:** `upcoming_milestones` returns every event, with no date window. No code uses "today" or timezones.

### 1.7 LLM planner advertises tools that do not exist — HIGH
- `src/agent/llm_planner.py:55,66` offers a tool and query types that the executor does not have:
  - `compare_contract_amendments` is not registered.
  - Three of its four advertised graph query types (`contracts_involving_party`, `contracts_with_governing_law`, `cross_contract_dependencies`) are not handled (`tools.py:214-251`).
- The executor ignores tool failure status, so these plans fail silently.
- **Fix:** generate the planner spec from `ToolRegistry.list_tools()` and show tool failures in the response.

### 1.8 Security and privacy gaps — HIGH/MEDIUM
- `.env.example` ships `CONTRACTLENS_ANON_ROLE=admin`. Anyone who copies it for a non-production host gives anonymous users upload, delete and clear rights.
- **Prompt injection:**
  - The evidence delimiter `</UNTRUSTED_DOCUMENT_CONTENT>` is not escaped inside contract text (`rag/prompts.py:102-129`).
  - Uploaded filenames go into prompts.
  - Planner output is not validated beyond the tool name. The LLM controls `top_k` with no cap.
- **Information disclosure:**
  - `/metrics` is unauthenticated.
  - `/api/health` returns raw exception text and model names.
  - `/api/ops/summary` (viewer role, which can be anonymous) shows other users' IP-based client ids and recent queries.
- **Untrusted PDFs:** they are parsed in-process with PyMuPDF. There is no page limit, no timeout and no sandbox, so a PDF bomb stalls the single worker. There is no limit on the number of files per upload.
- **Orphaned uploads on partial failure:** `upload_contract` writes each file to disk while validating (`server.py:594`). If a later file in the same request fails with 413/409/400, the earlier files stay in `Data/uploads/`. `list_source_pdfs` loads every PDF in that folder, so they **reappear after a restart**.
- **Delete is not a delete:** removing an uploaded contract leaves its parsed text (`.state/*.json`) and embeddings on disk. For a legal-documents product, that is a data-retention and right-to-erasure problem.
- **Frontend key handling:** the key is entered with `window.prompt` (plaintext). Three parallel 401s give three stacked prompts. A wrong key is never cleared (`clearApiKey` is unused).
- **Missing headers:** no CSP or HSTS on the API or on Vercel.

### 1.9 Repo hygiene and legal — MEDIUM
- **Bundled PDFs:** 18 third-party contracts (~17 MB) are committed. They appear to be EDGAR exhibits, but there is no source or accession list. They contain named people's business emails and phone numbers. There is **no LICENSE** file.
- **Committed model files:** `experiments/reranking/.cache/` (4.4 MB ONNX model plus `__MACOSX/._*` files) is committed, even though `.gitignore` lists `experiments/`.
- **Author's local path:** `r"c:\Users\hiten\Downloads\ContractLens\Data\raw"` is hardcoded in 10 test and experiment files. The experiment scripts are not portable.
- **Links to a local file:** `Data/corpus_report.md` links to `file:///c:/Users/hiten/...`.
- **Docs contradict the data:** the obligations README maps doc ids to the wrong contracts. (Correction, 2026-12-18: an earlier draft also listed EVALUATION.md's "9 contracts, 353 pages" as wrong. It is right: the chunking experiment used 9 target contracts, per `experiments/chunking/README.md`.)
- **Frontend leftovers:** `frontend/README.md` is the Vite template, and `assets/react.svg`, `vite.svg`, `hero.png` and `public/icons.svg` are unused.
- **Dead code:**
  - `src/retrieval/nvidia_embed.py`
  - `frontend/src/services/api.js`, a second API layer nobody imports
  - `CompareContractAmendmentsTool`, `INTENT_KEYWORDS`, `OBLIGATION_SECTION_KEYWORDS`
  - The `AgentContext.metadata` path in `tools.py:146`, which never runs
- **Layering:** production code imports `experiments.evaluation.benchmark_schema` (`src/retrieval/evaluation.py:19`, via `src/retrieval/__init__.py`), so `src` cannot be deployed without `experiments/`.
- **Agent configuration:** a large AI-agent configuration (`AGENTS.md`, `.agents/`, `docs/internal/agent-context/`) sits next to the product docs, and its STATUS claims are out of date.

---

## 2. Functional and UX bugs (MEDIUM)

**Streaming (SSE):**
- `/api/query/stream` is not real streaming. It computes the whole answer, then emits it word by word.
- It always sends "Claims verified against cited clauses", even when verification failed (`server.py:920`).
- The client ignores `event: error` (`App.jsx:259-302`), so a failure shows as a blank answer bubble.
- The client parser splits on `\n\n` only and reads single-line `data:` only.
- There is no AbortController anywhere. A reset during a stream lets old tokens overwrite the new chat, and fast contract switching shows stale details.

**Document IDs:**
- Document ids are positional (`doc_NN` by sort order, `server.py:354`). Changing the corpus renumbers contracts, which breaks bookmarks, cached answers and the hardcoded `doc_03` link.

**Conversation and query routing:**
- `conversation_id` is accepted but never used. There is no multi-turn memory, though the UI looks conversational.
- Keyword refusals reject real questions. `\bweather\b` refuses "Are severe weather events force majeure?" (`router.py:94-105`).
- `_extract_payment_term_candidate` returns `"30"` when no number is found (`router.py:363`).

**Error handling and UI states:**
- The initial load swallows errors. A backend that is down or still loading looks like "0 contracts (Clean)".
- Clearing the workspace has no confirmation, and there is no UI for the existing `/api/contracts/restore`.
- Amendment-intent detection is `includes('amend'|'change'|'diff')` (`App.jsx:195`). It fires on "exchange" and "difference" and adds an extra blocking request.

**Deployment config:**
- `vercel.json` builds with `npm install`, not `npm ci`.
- The API base silently falls back to `http://127.0.0.1:8000` when `VITE_API_BASE` is missing.

**Accessibility:**
- There are no `aria-*` or `role` attributes in the components checked.
- Clickable `<div>`s (contract rows, the upload zone) are not keyboard reachable.
- There is no `aria-live` region for streamed answers, and focus outlines are removed.

---

## 3. Scalability and architecture limits

| Limit | Evidence | Effect |
|---|---|---|
| Single process, all state in memory | `CorpusState` class attributes, `--workers 1` | No horizontal scaling. A restart reparses or reloads everything. Rate limit and query cache are per process |
| No database | `src/repositories/memory.py` only | No users, tenants, audit trail or history |
| Single shared corpus | All users see and can modify the same contracts | Not usable by more than one organisation. One admin can clear everything |
| Ingestion is synchronous in the request | `upload_contract` parses inside the HTTP call (minutes for a large PDF), and the full index is rebuilt per upload | Timeouts. The cost of each upload grows with corpus size |
| BM25 without an inverted index, dense search by full argsort | `lexical.py:97-118`, `neural_dense.py:222` | O(N) per query. Fine for 18 docs, not for thousands |
| Catalog rebuilt per query | `server.py:839`, `agent.py:157` | Per-query cost grows with corpus size |
| LLM client | `nvidia_provider.py`: urllib, 2 retries, no jitter, no Retry-After, no circuit breaker. Generator retries again | A dead endpoint adds about 90 s per request and blocks thread-pool workers |
| Embedding failures | Cached as zero vectors permanently (`neural_dense.py:201`) | A transient outage permanently blinds those chunks |
| No OCR | Scanned PDFs are rejected (`server.py:611`) | Many real contracts are scans |
| Cold parse | 301.6 s for 18 PDFs **[RAN]** | Slow onboarding for large portfolios |

---

## 4. Path to production grade

### Phase A — Safety and honesty (days)
1. Sanitise rendered markdown (1.1), and add a CSP on Vercel and HSTS on the API.
2. Withhold or clearly label anything not verified. Stop sending a fixed "verified" status. Label fallback answers as "quotes, not an answer".
3. Change the `.env.example` default to `ANON_ROLE=viewer`, authenticate `/metrics`, and strip exception text from `/api/health`. Remove IPs and queries from `ops/summary`, or require admin for it.
4. Fix the upload orphan bug. Make delete remove the parse cache and embeddings.
5. Upgrade `python-multipart`, `orjson` and `python-dotenv`. Pin `tokenizers` or replace FlashRank. Add `pip-audit` and `npm audit` to CI.
6. Correct the README, STATUS and experiment READMEs so they report only what was measured.

### Phase B — Correctness and generalisation (weeks)
1. Delete the corpus special cases (1.3). Add a CI check that fails on known corpus party names and doc ids appearing in `src/`.
2. Date handling: parse to ISO with `dateutil`, and fix month, year, business-day and direction math with unit tests per phrase.
3. Fix the extractor regexes in 1.6. Replace hand-made risk rules with tested clause classifiers, or an LLM extraction step with a schema plus verification.
4. Real verification:
   - Check each answer sentence for entailment against verbatim spans, with a party/role check.
   - Generate the planner's tool spec from the registry.
   - Escape delimiters in evidence and validate planner arguments.
5. **Evaluation:**
   - Build a labelled set on contracts the code was never tuned on. CUAD (510 contracts, 41 clause types) is a public option.
   - Report precision and recall per extractor and answer accuracy, with confidence intervals.
   - Validate the scorer against human judgement.
   - Remove the hardcoded metrics and the scripted-LLM benchmarks.
6. Frontend tests (Vitest + Testing Library, Playwright for the chat flow). Raise backend tests to cover behaviour on unseen contracts, not just these 18.

### Phase C — Platform (weeks to months)
| Need | Suggested approach |
|---|---|
| Persistence | Postgres for documents, extractions, users, audit log, conversation history. Object storage (S3/GCS) for PDFs, encrypted at rest |
| Retrieval at scale | pgvector or a vector DB with metadata pre-filtering by tenant/doc. OpenSearch/Tantivy for BM25 |
| Ingestion | Background job queue (Celery/RQ/Arq) with status polling. Sandboxed PDF parsing with page/time limits. OCR (Tesseract or a cloud OCR) |
| Multi-tenancy & auth | OIDC/SSO login, per-organisation workspaces, row-level access control, audit logging of every read/delete |
| Concurrency | Immutable index snapshots swapped atomically. Stateless API workers (several, behind a load balancer). Shared rate limit/cache in Redis |
| LLM layer | httpx client with pooling, jittered backoff, Retry-After, circuit breaker, total deadline. Token budgets and cost tracking per tenant. Model-version pinning |
| Observability | OpenTelemetry traces across retrieval → LLM → verifier. Sentry on frontend and backend. Dashboards for fallback rate, refusal rate, verification failures |
| Data governance | Retention policy, true deletion (files, caches, embeddings, logs), DPA-ready handling of contract text sent to the LLM provider, documented data flows |
| Frontend | Split `App.jsx` (725 lines) into hooks and routes (React Router). One typed API client (TypeScript). Error, loading and empty states. Accessibility pass. Code splitting |
| Release engineering | CI: lint, type-check, tests, audits, Docker build, eval gate on a held-out set. Staging environment. Versioned migrations |
| Legal | LICENSE file. Provenance list (EDGAR URLs) for sample PDFs, or replace them with synthetic contracts. Remove the committed model cache from history |

---

## 5. What is good

- **Upload handling:** reads files in chunks under a 25 MB limit, checks the PDF magic bytes, guards against path traversal and refuses same-content duplicates.
- **API keys:** compared in constant time (`hmac.compare_digest`), with roles. Production without keys falls back to read-only.
- **Hosting resilience:** blank-env handling (`src/env.py`) and non-blocking startup with a separate `/healthz`.
- **Parse cache:** keyed by SHA-256 plus parser version, with atomic writes.
- **Honest UI labels:** the UI shows "Quoted from contract · relevance not checked", and `metadata.answers_question_checked` exists.
- **Metrics and logging:** Prometheus metrics and JSON logs with request ids.
- **Docker image:** non-root user, parse cache baked in, data volume declared.
- **Provenance model:** the page/block/bbox data model is a solid base for citations.
- **Tests:** 254 passing backend tests, though most are tied to the sample corpus.
