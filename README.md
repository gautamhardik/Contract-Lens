# ContractLens

Ask questions about your business contracts and get answers that cite the exact clause and page. ContractLens also extracts obligations and deadlines, compares amendments with the agreements they change, and flags risky terms.

## What it does

| Capability | How |
|---|---|
| Grounded Q&A | Hybrid retrieval (BM25 + neural embeddings) → LLM answer with `[E#]` evidence ids → claim checks (surface facts, then meaning) → citations with page and bounding box |
| Obligations & deadlines | Rule-based extraction of 3,000+ obligations and lifecycle events from the 18-contract sample corpus |
| Amendments | Links an amendment to its parent agreement and produces a section-by-section before/after diff |
| Risk signals | Rule-based flags for auto-renewal, aggressive payment terms and short cure periods (precision not yet measured) |
| Portfolio | Cross-contract knowledge graph: parties, governing law, payment terms |

Every answer carries a label:

| Label | Meaning |
|---|---|
| `supported` | Every claim the model listed passed the checks against its cited clause (see `metadata.verified` below) |
| `partially_supported` | Some claims verified, some not |
| `insufficient_evidence` | The contracts do not contain the answer (the system refuses rather than guesses) |
| `general_knowledge` | A definition of a term, not a claim about a contract |
| `unsupported` / `contradicted` | Claims could not be verified, or the clause says otherwise |

and an `answer_mode`: `llm`, `offline` (no LLM configured), `fallback` (LLM failed; answer quotes the contract) or `structured`.

In `offline` and `fallback` mode the answer is a set of verbatim quotes. `supported` then means only that the quotes are accurate; nothing has checked that they answer the question. The API reports this as `metadata.answers_question_checked: false` and the UI shows "Quoted from contract · relevance not checked" instead of "Verified".

`metadata.verified` is the one flag clients should rely on: it is `true` only when a language model answered, every claim in it passed the surface checks against its cited clause, and the meaning check ran and agreed (`metadata.meaning_checked: true`). Comparison tables (`answer_mode: structured`) are built from extracted fields: at most `partially_supported`, never `verified`. An LLM answer whose claims are `unsupported` or `contradicted` is withheld (`metadata.answer_withheld: true`): the response says no verified answer was found and cites the closest clauses.

Answers are shown while they are written. That text has not been checked yet, so the UI labels it "Draft · not checked yet", then "Checking against the clauses…", and replaces it with the checked answer, which can differ or be withheld. `POST /api/query/stream` sends it as `draft` events; `CONTRACTLENS_STREAM_DRAFTS=off` sends checked answers only.

How answers are checked:

1. **Surface checks** (`src/rag/verifier.py`, deterministic): the cited passage exists, and the parties, negations and quantities in each claim appear in it; numbers in the answer text must appear in the cited clauses.
2. **Meaning check** (`src/rag/judge.py`): a second, narrow model call reads each claim next to only the passages it cites and rules `supported`, `not_supported` (broader than the clause, drops a condition, wrong party) or `contradicted`. It can reject what the surface checks accepted. The other way round it only softens: a claim they called contradicted on wording alone (never a wrong number or date) counts as partly supported when the meaning check finds the clause supports it, so the answer is shown as not fully verified instead of hidden. If it cannot run (model down, request time budget used up) the answer is labelled "facts match the clauses · meaning not checked", never "checked". Switching it off (`CONTRACTLENS_ANSWER_JUDGE=off`) saves one model call (about 8 s) per question, but then no answer is labelled checked.

3. **One correction** (`src/rag/repair.py`): an answer these checks reject goes back to the model once with what they found ("the clause only restricts Party B"). The new answer goes through the same checks; if it fails too, it is withheld. `CONTRACTLENS_CORRECT_ANSWERS=off` turns this off.

A statement whose complete dates are all in the cited clause, and which the meaning check supports, counts as supported even when it is too short for the word comparison. When a contract gives itself several dates (opening, start of the term, signatures), an answer about its date names each one.

Limits: the meaning check is the same model family judging its own answer, so it shares some of its blind spots; it checks the sentences, bullets and table rows that cite a clause, plus a yes/no on whether the answer says more than they do.

### Answer formats

Ask for a form and the answer uses it, built only from the contract text (`src/rag/formats.py`). Only the requested format's instruction is added to the prompt, so ordinary questions cost no extra tokens on the free model.

| Ask for | You get |
|---|---|
| table, comparison ("compare", "side by side", "vs") | a markdown table; comparisons get one column per contract |
| summary, executive summary, TL;DR, key points / bullets | a lead sentence and bullets; the executive summary adds watch-outs (≤ 200 words) |
| Q&A / FAQ | question-and-answer pairs with sections |
| essay, plain English | paragraphs; plain English explains legal terms for non-lawyers |
| report, legal memo (IRAC) | sectioned document: summary / key terms / obligations / risks / open questions, or question / short answer / clauses / analysis / conclusion |
| contract abstract (key terms, term sheet) | a Term \| Detail table: parties, dates, renewal, termination, payment, law, liability, confidentiality |
| obligations register, risk register | Party \| Obligation \| Deadline \| Section, or Risk \| Clause \| Why \| Severity (labelled as an assessment) \| Point to check |
| timeline / key dates, checklist / due diligence, step-by-step | dated table, `- [ ]` checklist, numbered procedure |
| glossary, negotiation points | defined terms; clause-by-clause asks (labelled as suggestions) |
| email / letter, slides, CSV / JSON | a draft with placeholders, a slide outline, a fenced data block |
| "… in Spanish" (and 18 other languages) | the answer in that language; claims stay in the contract's language so they can still be checked |

Follow-ups reuse the previous question: after an answer, "make that a table", "now as a memo" or the **Reformat** buttons under the answer re-ask it in the new form (`previous_query` in `POST /api/query`). Each answer returns the completed question (`metadata.resolved_query`), and sending that back keeps a chain of follow-ups on topic: "what about Beta?" asks the same question about Beta, "and how much notice?" stays in the contract just discussed. Search ignores the format words, so "draft a memo on whether X can terminate" searches for "whether X can terminate".

### Models

Chat: NVIDIA's free API (`NVIDIA_MODEL_NAME`, default Nemotron 3.5 Super) with OpenRouter as backup when `OPENROUTER_API_KEY` is set. With a backup, NVIDIA gets one try (at most 40 s; 12 s to the first word when streaming, 14 s for the check) and OpenRouter answers on failure, itself falling back through `OPENROUTER_FALLBACK_MODELS` (default: Nemotron Lightning, Gemma 4 31B, Gemma 4 26B, all free). Measured 2026-12-22 on three verified questions with the app's own prompts: Nemotron 3.5 Super and Qwen4 35B answered all three correctly; Kimi, MiniMax, GLM, StepFun and Inkling on NVIDIA's free API timed out, and several listed models are not available to a free key. OpenRouter's free models are shared by all its users and are sometimes rate-limited upstream; its free tier allows 50 requests a day.

Answers use no hidden model reasoning by default (`NVIDIA_THINKING=on` restores it): it made them 3-4 times slower and no more accurate. An ordinary question waits 22 s for NVIDIA before switching to the backup. Answers are kept in `Data/cache/answers.json`, so repeats stay instant after a restart until the contracts, code or model settings change.

Embeddings: every embedding model on NVIDIA's free API was unavailable to this key on 2026-12-22 (down or not enabled), and OpenRouter's free embedding models run on the same NVIDIA service. Search then uses BM25 + LSA and retries the neural model every 10 minutes.

An in-app embedding model is available as an option (`CONTRACTLENS_DENSE=local`, `pip install -r requirements-local-embeddings.txt`; `src/retrieval/local_dense.py`). It is off by default because it did not help on contracts the system was not tuned on. Mean reciprocal rank of the right passage (`scripts/eval_retrieval.py --dense …`, files `experiments/evaluation/retrieval_*.json`, 2026-12-22):

| Search | CUAD, 102 unseen contracts | CUAD, question names the contract | 18 bundled contracts |
|---|---|---|---|
| BM25 only | 0.596 | 0.579 | **0.817** |
| BM25 + LSA (default) | **0.601** | **0.626** | 0.663 |
| BM25 + bge-small-en-v1.5 (in app, 67 MB) | 0.584 | 0.555 | 0.726 |
| BM25 + potion-retrieval-32M (in app, static) | 0.565 | 0.569 | 0.724 |

The bge option would also add about 90 MB of packages to the Vercel function (366 MB today, limit 500 MB) and fetch the model on each cold start.

## Architecture

```
PDF ─► StructuralReconstructor (PyMuPDF, blocks + bboxes) ─► parse cache (Data/cache)
     ─► Intelligence / Obligation / Lifecycle extractors
     ─► Chunker ─► BM25 + NVIDIA embeddings (cached) ─► Hybrid RRF retriever
     ─► Knowledge graph, risk detector, amendment engine

Question ─► Query understanding ─► document resolver (which contract?) ─► router
         ─► planner (rules; LLM only for open questions) ─► tools
         ─► evidence bundle ─► LLM answer ─► claim verifier ─► labelled answer + citations
```

- Backend: FastAPI (`src/api/server.py`), Python 3.12+.
- Storage (`src/storage/`): local files by default; Neon Postgres + Vercel Blob when `DATABASE_URL` is set (the hosted deployment).
- OCR for scanned PDFs (`src/ingestion/ocr.py`): OCR.space free API or the NVIDIA vision model; off without a key.
- Frontend: React + Vite (`frontend/`).
- LLM and embeddings: NVIDIA NIM (`src/rag/nvidia_provider.py`, `src/retrieval/neural_dense.py`). Without a key the system runs fully offline with extractive answers.

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env            # add NVIDIA_API_KEY for LLM answers (optional);
                                # set CONTRACTLENS_ANON_ROLE=admin to upload/delete locally
python scripts/build_parse_cache.py   # one-time: parse the sample contracts
uvicorn src.api.server:app --port 8000
cd frontend && npm ci && npm run dev  # http://localhost:5173
```

## Deploy

**Vercel (free Hobby plan) with Neon Postgres and Vercel Blob:** one project serves the frontend and the API. Step-by-step guide, free-tier budgets and limits: [`docs/DEPLOY_VERCEL.md`](docs/DEPLOY_VERCEL.md).

**Docker** (a single server with its own disk):

```bash
docker compose up --build   # parse cache is baked into the image; starts in seconds
```

Production requires `CONTRACTLENS_API_KEYS` (`key:role` pairs; roles `viewer`, `admin`). A frontend on another origin also needs `CONTRACTLENS_CORS_ORIGINS` and `VITE_API_BASE`. See `.env.example`.

## Operate

- `GET /api/health` – readiness (503 if the corpus is not loaded or the LLM model is unavailable); details only for admin keys
- `GET /metrics` – Prometheus metrics (latency, LLM calls/tokens/failures, fallback answers, ingestion); admin key
- `GET /api/ops/summary` – live operational summary; admin key
- Uploads: PDF only, ≤`CONTRACTLENS_MAX_UPLOAD_MB` (25; 4 on Vercel) per file, ≤`CONTRACTLENS_MAX_UPLOAD_PAGES` (500) pages, ≤`CONTRACTLENS_MAX_UPLOAD_FILES` (10) per request. Scanned PDFs are OCR'd when `OCR_SPACE_API_KEY` (or `OCR_PROVIDER=nvidia`) is set, up to `CONTRACTLENS_MAX_OCR_PAGES` (40) pages; otherwise they are rejected. Deleting an upload also deletes its parsed text and embeddings.
- Calls to the NVIDIA API (`src/rag/resilience.py`): each question has a total time budget (`CONTRACTLENS_QUERY_BUDGET_SECONDS`, 110); retries honour `Retry-After` and otherwise back off with random jitter (`NVIDIA_MAX_ATTEMPTS`, 3); after 5 consecutive failures calls pause for 30 s (circuit breaker, shown in `/api/health`) and answers fall back to quoting the contract.
- Public demo limits: questions are limited per visitor (`CONTRACTLENS_QUERY_RATE_LIMIT` 6/min, `CONTRACTLENS_QUERY_DAILY_LIMIT` 100/day) and for the whole site (`CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT` 1,500/day), because every question spends the shared free model quota; answers served from the cache and admin keys do not count. At most `CONTRACTLENS_MAX_CONCURRENT_QUERIES` (4) questions run at once; Stop or closing the page ends the remaining model calls. Adding, removing and clearing contracts need an admin key, entered with the key button in the app's sidebar.
- If NVIDIA's chat API cannot answer and `OPENROUTER_API_KEY` is set, the same question goes to OpenRouter (default: the free version of the same NVIDIA model; it has its own circuit breaker). The answer is credited to the provider that wrote it, and `/api/health` lists the backup. OpenRouter's free tier allows 50 requests a day, so it covers outages, not regular traffic.
- If the embeddings service is down, search uses the offline LSA method and retries every 10 minutes (`/api/health` → `dense_retrieval` says which is in use). An outage is never cached as "no vector".
- Request checks (`RequestGuardMiddleware`): changes sent by a browser from another website are refused, uploads need the admin role before their body is read, and bodies are limited (`CONTRACTLENS_MAX_UPLOAD_TOTAL_MB` 100 for uploads, 256 KB otherwise). Answers leave the server without drafts, passages searched or raw provider errors.
- Local document ids are remembered in `Data/uploads/.state/document_ids.json` and never reused.
- API reference: `/docs` (Swagger) and `/redoc` are public on purpose; they show the endpoints, not data.
- Runbooks and alert thresholds: [`docs/OPERATIONS.md`](docs/OPERATIONS.md)

## Quality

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

## Tests

```bash
pytest -q
```

`tests/test_postgres_store.py` needs `CONTRACTLENS_TEST_DATABASE_URL` (a disposable Postgres); see `docs/DEPLOY_VERCEL.md` for running it with no Postgres install.

## Repository layout

```
api/index.py    Vercel Python Function entrypoint
src/api         FastAPI app, auth, corpus store, observability
src/storage     corpus storage: local files, or Postgres + Blob
src/agent       understanding, router, planners, tools, executor
src/rag         prompts, LLM providers, answer generator, claim verifier
src/retrieval   chunking, BM25, embeddings, hybrid fusion, reranker
src/ingestion   PDF reconstruction and extraction
src/graph       contract knowledge graph
src/temporal    obligations timeline, amendment engine
src/risk        risk signals
frontend/       React UI
scripts/        cache build, evaluation gate
experiments/    research benchmarks and datasets
Data/raw        sample contracts (18 PDFs)
```

## Licence

Code: MIT (`LICENSE`). The sample contracts in `Data/raw/` are public SEC EDGAR filings by third parties and are not covered by it; sources are listed in [`Data/SOURCES.md`](Data/SOURCES.md).
