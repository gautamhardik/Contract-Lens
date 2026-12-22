# Deploying ContractLens on Vercel (free tier)

One Vercel project serves both the React frontend (static files) and the FastAPI
backend (one Python Function, `api/index.py`). The corpus lives in **Neon Postgres**
and **Vercel Blob**, so every serverless instance sees the same contracts. Every
service used here has a free plan; none needs a payment card for this setup.

| Piece | Service (free plan) | What it holds |
| :--- | :--- | :--- |
| Frontend + API | Vercel Hobby (personal, non-commercial use) | `frontend/dist`, `api/index.py` |
| Database | Neon, via the Vercel Marketplace | parsed contracts, embeddings, corpus version, rate-limit counters |
| PDF files | Vercel Blob | the uploaded and sample PDFs |
| LLM + embeddings (optional) | NVIDIA build.nvidia.com free API key | answers and neural retrieval; without it answers are extractive quotes and retrieval is BM25 + LSA |
| OCR (optional) | OCR.space free API key | text of scanned PDFs; without it scanned PDFs are rejected |

## How it works

- `vercel.json` builds `frontend/` and rewrites `/api/*`, `/healthz`, `/metrics` and the API docs to the Python
  Function; the app sees the original path. The browser only talks to this one origin.
- With `DATABASE_URL` set, the API uses `src/storage/postgres_store.py`:
  - On an instance's first request it loads every active contract from Postgres and
    builds the indices in memory (about 5 s for the 18 sample contracts).
  - Every change (upload, delete, clear, restore) bumps `cl_meta.corpus_version`.
    Other instances check it at most every 3 s and reload when it changed.
- An upload is parsed, OCR'd if scanned, stored and embedded inside the request
  (the function may run 300 s). Each file is its own request, because Vercel caps a
  request body at 4.5 MB: the per-file limit is 4 MB.
- Without `DATABASE_URL` (local development, Docker) nothing changes: files on disk.

## Steps

1. **Push the repository to GitHub.**
2. **Create the project:** vercel.com → Add New → Project → import the repository.
   Keep the root directory as the repository root; `vercel.json` sets the build.
   Node.js version (Settings → Build and Deployment): 24.x, as `frontend/package.json` requires.
3. **Add the database:** project → Storage → Create → **Neon** (Marketplace) → free
   plan → connect to the project. This sets `DATABASE_URL` (pooled) and related
   variables. Tables are created on first use.
4. **Add file storage:** project → Storage → Create → **Blob** → private access →
   connect to the project. This sets `BLOB_READ_WRITE_TOKEN`.
   (A public store also works if you set `CONTRACTLENS_BLOB_ACCESS=public`.)
5. **Environment variables** (project → Settings → Environment Variables):

   | Name | Value |
   | :--- | :--- |
   | `CONTRACTLENS_ENV` | `production` |
   | `CONTRACTLENS_API_KEYS` | `<a long random key>:admin` (needed to upload/delete) |
   | `CONTRACTLENS_ANON_ROLE` | `viewer` (visitors can browse and ask questions) |
   | `CONTRACTLENS_MAX_UPLOAD_MB` | `4` |
   | `VITE_MAX_UPLOAD_MB` | `4` |
   | `NVIDIA_API_KEY` | optional, free key from build.nvidia.com |
   | `OCR_SPACE_API_KEY` | optional, free key from ocr.space/ocrapi |
   | `OPENROUTER_API_KEY` | optional, free key from openrouter.ai; backup chat model when NVIDIA fails (50 free requests a day) |
   | `LLM_PROVIDER` | `none` if you leave `NVIDIA_API_KEY` empty |

   Optional limits for the public demo (defaults shown): `CONTRACTLENS_QUERY_RATE_LIMIT` 6 questions per visitor per minute, `CONTRACTLENS_QUERY_DAILY_LIMIT` 100 per visitor per day, `CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT` 1500 for the whole site per day. Counters live in Neon (`cl_rate`), so they hold across serverless instances.

   Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. To add or remove contracts on the deployed site, click the key button in the app's sidebar and paste this admin key; it is kept for that browser tab only.
6. **Deploy** (Deployments → Redeploy, or push a commit).
7. **Load the sample contracts** from your machine (needs the Vercel CLI, free):

   ```
   vercel link
   vercel env pull .env.production.local --environment=production
   python scripts/seed_database.py --env-file .env.production.local
   ```

   Re-running is safe. With `NVIDIA_API_KEY` in that file, embeddings are computed
   here, so visitors never wait for them. Delete `.env.production.local` afterwards
   (it holds secrets; `.gitignore` already excludes `.env*` files).
8. **Check:** open `https://<project>.vercel.app/api/health` → `"status": "healthy"`
   and `"loaded_documents": 18`.

## Free-tier budgets

| Limit | Value | Source |
| :--- | :--- | :--- |
| Vercel Function duration | 300 s max (`maxDuration` in `vercel.json`) | Vercel docs, Hobby plan |
| Vercel Function memory | 2 GB | Vercel docs, Hobby plan |
| Vercel Function request body | 4.5 MB | Vercel docs |
| Vercel Hobby monthly | 4 active-CPU hours, 1M invocations, 100 GB transfer; going over pauses the project (no bill) | Vercel docs |
| Vercel Blob (Hobby) | about 1 GB storage | [UNVERIFIED] third-party summary |
| Neon free | about 0.5 GB storage per project; compute suspends after 5 min idle | [UNVERIFIED] check console.neon.tech |
| OCR.space free | 25,000 requests/month, 1 MB and 3 pages per request (we send one page per request) | ocr.space/ocrapi [UNVERIFIED] |
| NVIDIA build.nvidia.com | free, rate-limited (about 40 requests/min) | third-party summaries [UNVERIFIED] |

Storage use for the 18 sample contracts: about 1.2 MB of gzipped parsed text in
Postgres plus 17 MB of PDFs in Blob; embeddings (2,114 chunks × 2048 floats) add
about 17 MB to Postgres.

## Known limits of this setup

- **Cold start:** the first request to a new instance loads the corpus (about 5 s,
  plus Neon waking up if it was idle). Later requests on that instance are fast.
- **Upload size:** 4 MB per PDF. Larger files would need direct browser-to-Blob
  uploads, which the Blob Python SDK does not offer.
- **Scanned PDFs:** up to 40 pages (`CONTRACTLENS_MAX_OCR_PAGES`), one OCR request
  per scanned page (pages with a text layer are skipped); OCR stops with a clear
  message after `CONTRACTLENS_OCR_BUDGET_SECONDS` (240), inside the 300 s function limit.
- **Metrics** (`/metrics`, `/api/ops/summary`) count only the instance that answers.

## Testing the Postgres path locally (no install)

PGlite (Postgres compiled to WebAssembly) runs through Node:

```
npx -y -p @electric-sql/pglite-socket pglite-server -p 54329 -m 4 --include-database-url --exit-after-run --run "sh -c 'CONTRACTLENS_TEST_DATABASE_URL=$DATABASE_URL python -m pytest -q tests/test_postgres_store.py'"
```

CI runs the same tests against a `postgres:16` service container.
