# Reference

Labels, checks, formats, models and settings. For the overview see the [README](../README.md).

## Answer labels and checks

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

## Answer formats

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

## Models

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
- Runbooks and alert thresholds: [`docs/OPERATIONS.md`](OPERATIONS.md)
