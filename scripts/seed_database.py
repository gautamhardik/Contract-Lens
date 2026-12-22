"""Load the sample contracts (Data/raw) into the hosted corpus: Neon Postgres + Vercel Blob.

Run once from your machine after creating the Vercel project, with the production
environment variables pulled locally (see docs/DEPLOY_VERCEL.md):

    vercel env pull .env.production.local
    python scripts/seed_database.py --env-file .env.production.local

Parsing uses the local parse cache (Data/cache), so the run takes about a minute plus
the PDF uploads. With NVIDIA_API_KEY set, chunk embeddings are computed here and stored
in Postgres, so no visitor request has to wait for them. Re-running is safe: contracts
already stored are skipped (a cleared one is brought back), and contracts stored by an
older parser version are parsed again.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env-file", help="dotenv file with DATABASE_URL and BLOB_READ_WRITE_TOKEN")
    ap.add_argument("--raw-dir", default=str(ROOT / "Data" / "raw"))
    ap.add_argument("--no-embed", action="store_true", help="skip computing embeddings")
    args = ap.parse_args()

    if args.env_file:
        from dotenv import load_dotenv
        load_dotenv(args.env_file, override=True)
    os.chdir(ROOT)

    from src.storage import database_url, get_store
    if not database_url():
        print("DATABASE_URL (or POSTGRES_URL) is not set.", file=sys.stderr)
        return 2
    store = get_store()
    print(f"Store: {store.kind}; files: {getattr(store, 'blobs', None).__class__.__name__}")

    from src.api.corpus_store import check_pdf_limits, parse_pdf
    from src.storage.base import UploadRejected

    def parse(path: str, doc_id: str):
        check_pdf_limits(Path(path))
        return parse_pdf(path, doc_id, use_cache=True)

    pdfs = sorted(Path(args.raw_dir).glob("*.pdf"), key=lambda p: p.name)
    t0 = time.perf_counter()
    added = skipped = 0
    for p in pdfs:
        try:
            sd = store.add_document(p.name, p.read_bytes(), parse, builtin=True)
            added += 1
            print(f"  + {sd.doc_id}  {p.name}  ({sd.document.page_count} pages)")
        except UploadRejected as exc:
            skipped += 1
            print(f"  = {p.name}: {exc}")
    print(f"Documents: {added} added, {skipped} skipped in {time.perf_counter() - t0:.0f}s")
    # Documents stored by an older parser version are parsed again here, not on a
    # visitor's request (that would take longer than a function may run).
    docs = store.load_documents(reparse_stale=True)

    from src.retrieval.local_dense import make_neural_retriever, neural_backend
    kind = neural_backend()
    if args.no_embed or not kind:
        print("Embeddings: skipped (retrieval uses BM25 + LSA until they exist).")
        return 0
    from src.retrieval.chunking import SectionAwareChunker
    chunks = [c for sd in docs for c in SectionAwareChunker().chunk(sd.document)]
    retriever = make_neural_retriever(kind)
    missing = retriever.missing_count(chunks)
    print(f"Embeddings: {missing} of {len(chunks)} chunks to compute with {retriever.model}")
    if missing:
        t1 = time.perf_counter()
        retriever.index(chunks)
        print(f"Embeddings stored in {time.perf_counter() - t1:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
