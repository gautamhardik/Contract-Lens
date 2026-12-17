"""Postgres corpus store (the Vercel + Neon deployment).

Runs only when CONTRACTLENS_TEST_DATABASE_URL points at a disposable Postgres database
(its cl_* tables are dropped). Locally, with no Postgres install:

    npx -y -p @electric-sql/pglite-socket pglite-server -p 54329 --include-database-url \
        --exit-after-run --run "python -m pytest tests/test_postgres_store.py"

with CONTRACTLENS_TEST_DATABASE_URL set from DATABASE_URL (see docs/DEPLOY_VERCEL.md).
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

DSN = os.environ.get("CONTRACTLENS_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DSN, reason="CONTRACTLENS_TEST_DATABASE_URL not set")

RAW = sorted(Path("Data/raw").glob("*.pdf"), key=lambda p: p.name)


def _fresh_store(tmp_path):
    import psycopg
    from src.storage.blobs import LocalDirBlobStorage
    from src.storage.postgres_store import PostgresCorpusStore
    with psycopg.connect(DSN, autocommit=True) as c:
        for t in ("cl_documents", "cl_meta", "cl_embeddings", "cl_rate"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.execute("DROP SEQUENCE IF EXISTS cl_doc_seq")
    return PostgresCorpusStore(DSN, blobs=LocalDirBlobStorage(str(tmp_path / "blob")))


def _parse(path, doc_id):
    from src.api.corpus_store import parse_pdf
    return parse_pdf(path, doc_id)


def test_documents_round_trip_and_versioning(tmp_path):
    from src.storage.base import UploadRejected
    store = _fresh_store(tmp_path)
    v0 = store.version()
    a = store.add_document(RAW[0].name, RAW[0].read_bytes(), _parse, builtin=True)
    b = store.add_document(RAW[1].name, RAW[1].read_bytes(), _parse)
    assert (a.doc_id, b.doc_id) == ("doc_01", "doc_02")
    assert store.version() == v0 + 2
    assert store.has_content(a.sha256)

    with pytest.raises(UploadRejected):
        store.add_document("copy.pdf", RAW[0].read_bytes(), _parse)

    docs = store.load_documents()
    assert [d.doc_id for d in docs] == ["doc_01", "doc_02"]
    assert docs[0].builtin and not docs[1].builtin
    assert docs[0].document.page_count == a.document.page_count
    assert docs[0].document.pages[0].blocks[0].normalized_text == a.document.pages[0].blocks[0].normalized_text
    assert store.blobs.get(b.source_ref) == RAW[1].read_bytes()

    # A built-in contract is hidden (restorable); an upload is deleted with its file.
    store.remove_document(a)
    store.remove_document(b)
    assert store.load_documents() == []
    assert not (tmp_path / "blob" / b.source_ref).exists()
    store.restore()
    assert [d.doc_id for d in store.load_documents()] == ["doc_01"]

    # Clearing hides everything; re-adding cleared content brings the same document back.
    store.clear(store.load_documents())
    assert store.load_documents() == []
    again = store.add_document(RAW[0].name, RAW[0].read_bytes(), _parse)
    assert again.doc_id == "doc_01"
    assert again.revived

    # A failed request that had revived a cleared upload hides it again (restorable),
    # instead of deleting it.
    store.clear(store.load_documents())
    up = store.add_document(RAW[1].name, RAW[1].read_bytes(), _parse)  # doc_02 was deleted above
    store.clear(store.load_documents())
    revived = store.add_document(RAW[1].name, RAW[1].read_bytes(), _parse)
    assert revived.revived and revived.doc_id == up.doc_id
    store.undo_add(revived)
    store.restore()
    assert up.doc_id in [d.doc_id for d in store.load_documents()]
    assert store.blobs.get(up.source_ref) == RAW[1].read_bytes()

    # Version bookkeeping: last_bumped is the value after this process's own change.
    before = store.version()
    store.clear(store.load_documents())
    assert store.last_bumped == before + 1 == store.version()


def test_failed_parse_leaves_nothing_behind(tmp_path):
    store = _fresh_store(tmp_path)

    def broken(path, doc_id):
        raise ValueError("cannot parse")

    with pytest.raises(ValueError):
        store.add_document("bad.pdf", b"%PDF-1.4 broken", broken)
    assert store.load_documents() == []
    assert not any((tmp_path / "blob").rglob("*.pdf"))


def test_embedding_cache_and_rate_limit(tmp_path):
    store = _fresh_store(tmp_path)
    cache = store.embedding_cache("m")
    cache.save({"k1": np.arange(4, dtype=np.float32), "k2": np.ones(4, dtype=np.float32)})
    got = cache.load(["k1", "k2", "k3"])
    assert set(got) == {"k1", "k2"} and got["k1"].tolist() == [0, 1, 2, 3]
    assert cache.known(["k1", "k3"]) == {"k1"}
    assert cache.forget(["k1"]) == 1
    assert set(cache.load(["k1", "k2"])) == {"k2"}

    assert [store.rate_limit_hit("c", 2) for _ in range(3)] == [True, True, False]
    assert store.rate_limit_hit("other", 2) is True


def test_api_on_postgres_store(tmp_path, monkeypatch):
    """The API loads lazily from Postgres, ingests uploads into it, and picks up a
    change made by another instance."""
    from fastapi.testclient import TestClient
    from src.api import server
    from src.storage import set_store

    monkeypatch.setenv("CONTRACTLENS_VERSION_CHECK_SECONDS", "0")
    monkeypatch.setenv("CONTRACTLENS_DENSE", "lsa")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    store = _fresh_store(tmp_path)
    for p in RAW[:2]:
        store.add_document(p.name, p.read_bytes(), _parse, builtin=True)
    set_store(store)
    server.state.is_loaded = False
    try:
        with TestClient(server.app) as client:
            listed = client.get("/api/contracts").json()
            assert [c["document_id"] for c in listed] == ["doc_01", "doc_02"]

            up = client.post("/api/contracts/upload",
                             files={"file": ("third.pdf", RAW[2].read_bytes(), "application/pdf")})
            assert up.status_code == 200, up.text
            assert up.json()["document_id"] == "doc_03"
            dup = client.post("/api/contracts/upload",
                              files={"file": ("again.pdf", RAW[2].read_bytes(), "application/pdf")})
            assert dup.status_code == 409

            q = client.post("/api/query", json={"query": "What is the governing law?"})
            assert q.status_code == 200 and q.json()["answer"]

            # Another instance removes a contract: this one reloads on its next request.
            other = [d for d in store.load_documents() if d.doc_id == "doc_02"][0]
            store.remove_document(other)
            ids = [c["document_id"] for c in client.get("/api/contracts").json()]
            assert ids == ["doc_01", "doc_03"]

            assert client.delete("/api/contracts/doc_03").status_code == 200
            assert [d.doc_id for d in store.load_documents()] == ["doc_01"]
    finally:
        set_store(None)
        server.state.is_loaded = False
