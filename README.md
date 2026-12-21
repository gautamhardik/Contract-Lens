# ContractLens

Ask questions about your business contracts and get answers that cite the exact clause and page. ContractLens also extracts obligations and deadlines, compares amendments with the agreements they change, and flags risky terms.

## What it does

| Capability | How |
|---|---|
| Grounded Q&A | Hybrid retrieval (BM25 + neural embeddings) → LLM answer with `[E#]` evidence ids → independent claim verification → citations with page and bounding box |
| Obligations & deadlines | Rule-based extraction of 3,000+ obligations and lifecycle events from the 18-contract sample corpus |
| Amendments | Links an amendment to its parent agreement and produces a section-by-section before/after diff |
| Risk signals | Rule-based flags for auto-renewal, aggressive payment terms and short cure periods (precision not yet measured) |
| Portfolio | Cross-contract knowledge graph: parties, governing law, payment terms |

Every answer carries a label:

| Label | Meaning |
|---|---|
| `supported` | Every claim the model listed was matched to a cited clause by word overlap (see `metadata.verified` below) |
| `partially_supported` | Some claims verified, some not |
| `insufficient_evidence` | The contracts do not contain the answer (the system refuses rather than guesses) |
| `general_knowledge` | A definition of a term, not a claim about a contract |
| `unsupported` / `contradicted` | Claims could not be verified, or the clause says otherwise |

and an `answer_mode`: `llm`, `offline` (no LLM configured), `fallback` (LLM failed; answer quotes the contract) or `structured`.

In `offline` and `fallback` mode the answer is a set of verbatim quotes. `supported` then means only that the quotes are accurate; nothing has checked that they answer the question. The API reports this as `metadata.answers_question_checked: false` and the UI shows "Quoted from contract · relevance not checked" instead of "Verified".

`metadata.verified` is the one flag clients should rely on: it is `true` only when a language model answered and every listed claim was matched to a cited clause. Comparison tables (`answer_mode: structured`) are built from extracted fields and are never `verified`. An LLM answer whose claims are `unsupported` or `contradicted` is withheld (`metadata.answer_withheld: true`): the response says no verified answer was found and cites the closest clauses.

Limits of the check: matching is by word overlap with the cited clause, so it does not yet catch a claim that swaps the parties or reverses a condition, and it checks the claims the model lists rather than every sentence of the answer.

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
- Runbooks and alert thresholds: [`docs/OPERATIONS.md`](docs/OPERATIONS.md)

## Quality

`scripts/evaluate.py` sends the 40-question gold set (`experiments/evaluation/benchmark_dataset.py`) and the 60-question adversarial set through the real API and checks answers against the expected answers. CI runs it as a release gate (`.github/workflows/ci.yml`): ≥85 % correct, 100 % refusals on unanswerable questions, no wrong answer labelled `supported`. The gate runs on `main` when the `NVIDIA_API_KEY` repository secret is set; without it the job is skipped with a notice.

Limits of this gate: the questions were written by the same author on the same 18 contracts the extraction rules were developed on, an answer counts as correct at ≥60 % token overlap with the expected answer, and a refusal is recognised by phrase lists. No `evaluate.py` result is committed. Accuracy on contracts the system has not seen has not been measured.

The numbers in `experiments/*/README.md` and `docs/agent-context/STATUS.md` are not evidence of accuracy: several were produced with a scripted mock LLM, with retrieval restricted to the correct document, or with metrics that are 100 % by construction. See `docs/AUDIT_FINDINGS.md` §1.4.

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
