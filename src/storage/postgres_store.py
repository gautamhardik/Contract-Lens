"""Corpus in Postgres (Neon free tier) with PDFs in Vercel Blob.

Tables (created on first use):
- cl_documents   one row per contract: id, filename, content hash, Blob reference, flags,
                 parser version and the parsed CanonicalDocument (gzipped JSON, ~70 KB).
- cl_meta        corpus_version, bumped by every change so other instances reload.
- cl_embeddings  embedding vectors keyed by hash(model, chunk text).
- cl_rate        per-minute request counters shared by all instances.

Every operation opens a short connection (Neon's pooled endpoint suits that), so the
store works from many short-lived serverless instances at once.
"""
from __future__ import annotations

import gzip
import logging
import os
import random
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Dict, Iterable, List, Optional

import numpy as np

from src.models.canonical import CanonicalDocument
from src.storage.base import CorpusStore, EmbeddingCache, ParseFn, StoredDocument, UploadRejected
from src.storage.blobs import BlobStorage, default_blob_storage, safe_name

logger = logging.getLogger("contractlens.storage")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS cl_documents (
        doc_id TEXT PRIMARY KEY,
        seq BIGINT NOT NULL UNIQUE,
        filename TEXT NOT NULL,
        sha256 TEXT NOT NULL UNIQUE,
        source_ref TEXT NOT NULL,
        builtin BOOLEAN NOT NULL DEFAULT FALSE,
        hidden BOOLEAN NOT NULL DEFAULT FALSE,
        parser_version TEXT NOT NULL,
        canonical_gz BYTEA NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    "CREATE SEQUENCE IF NOT EXISTS cl_doc_seq",
    "CREATE TABLE IF NOT EXISTS cl_meta (key TEXT PRIMARY KEY, value BIGINT NOT NULL)",
    "INSERT INTO cl_meta (key, value) VALUES ('corpus_version', 1) ON CONFLICT (key) DO NOTHING",
    "CREATE TABLE IF NOT EXISTS cl_embeddings (key TEXT PRIMARY KEY, dim INT NOT NULL, vec BYTEA NOT NULL)",
    """CREATE TABLE IF NOT EXISTS cl_rate (
        client_id TEXT NOT NULL, minute BIGINT NOT NULL, hits INT NOT NULL,
        PRIMARY KEY (client_id, minute))""",
]


def _gz(doc: CanonicalDocument) -> bytes:
    return gzip.compress(doc.model_dump_json().encode("utf-8"), compresslevel=6)


def _ungz(data: bytes) -> CanonicalDocument:
    return CanonicalDocument.model_validate_json(gzip.decompress(bytes(data)))


class PgEmbeddingCache(EmbeddingCache):
    def __init__(self, store: "PostgresCorpusStore"):
        self.store = store

    def load(self, keys: Iterable[str]) -> Dict[str, np.ndarray]:
        keys = list(dict.fromkeys(keys))
        out: Dict[str, np.ndarray] = {}
        with self.store.conn() as c:
            for i in range(0, len(keys), 1000):
                rows = c.execute("SELECT key, vec FROM cl_embeddings WHERE key = ANY(%s)", (keys[i:i + 1000],)).fetchall()
                out.update({k: np.frombuffer(bytes(v), dtype=np.float32) for k, v in rows})
        return out

    def known(self, keys: Iterable[str]) -> set:
        keys = list(dict.fromkeys(keys))
        out: set = set()
        with self.store.conn() as c:
            for i in range(0, len(keys), 1000):
                out.update(r[0] for r in c.execute("SELECT key FROM cl_embeddings WHERE key = ANY(%s)",
                                                   (keys[i:i + 1000],)).fetchall())
        return out

    def save(self, vectors: Dict[str, np.ndarray]) -> None:
        if not vectors:
            return
        rows = [(k, int(v.shape[0]), np.asarray(v, dtype=np.float32).tobytes()) for k, v in vectors.items()]
        with self.store.conn() as c:
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO cl_embeddings (key, dim, vec) VALUES (%s, %s, %s) "
                    "ON CONFLICT (key) DO UPDATE SET dim = EXCLUDED.dim, vec = EXCLUDED.vec", rows)

    def forget(self, keys: Iterable[str]) -> int:
        keys = list(keys)
        if not keys:
            return 0
        with self.store.conn() as c:
            return c.execute("DELETE FROM cl_embeddings WHERE key = ANY(%s)", (keys,)).rowcount


class PostgresCorpusStore(CorpusStore):
    kind = "postgres"
    shared = True

    def __init__(self, dsn: str, blobs: Optional[BlobStorage] = None):
        self.dsn = dsn
        self.blobs = blobs or default_blob_storage()
        self._schema_ready = False
        self._schema_lock = threading.Lock()

    # --- connection ----------------------------------------------------------------
    @contextmanager
    def conn(self):
        import psycopg
        # prepare_threshold=None: no server-side prepared statements, which a pooled
        # (PgBouncer transaction mode) endpoint such as Neon's "-pooler" host rejects.
        with psycopg.connect(self.dsn, autocommit=True, prepare_threshold=None, connect_timeout=15) as c:
            self._ensure_schema(c)
            yield c

    def _ensure_schema(self, c) -> None:
        if self._schema_ready:
            return
        with self._schema_lock:
            if not self._schema_ready:
                for attempt in range(2):
                    try:
                        for stmt in SCHEMA:
                            c.execute(stmt)
                        break
                    except Exception:
                        # Two cold instances creating the tables at once can collide
                        # ("IF NOT EXISTS" is not race-free in Postgres); retry once.
                        if attempt:
                            raise
                        time.sleep(0.5)
                self._schema_ready = True

    def _bump(self, c) -> None:
        v = c.execute("UPDATE cl_meta SET value = value + 1 WHERE key = 'corpus_version' RETURNING value").fetchone()[0]
        self.bump_count += 1
        self.last_bumped = int(v)

    # --- CorpusStore ---------------------------------------------------------------------
    def version(self) -> int:
        with self.conn() as c:
            return int(c.execute("SELECT value FROM cl_meta WHERE key = 'corpus_version'").fetchone()[0])

    def load_documents(self, max_docs: Optional[int] = None, reparse_stale: bool = False) -> List[StoredDocument]:
        """Active documents. A document stored by an older parser version is served as
        stored unless `reparse_stale` (scripts/seed_database.py): re-parsing every PDF
        takes minutes, longer than a serverless request may run."""
        from src.api.corpus_store import PARSER_CACHE_VERSION
        sql = ("SELECT doc_id, filename, sha256, source_ref, builtin, parser_version, canonical_gz "
               "FROM cl_documents WHERE NOT hidden ORDER BY seq")
        if max_docs is not None:
            sql += f" LIMIT {int(max_docs)}"
        with self.conn() as c:
            rows = c.execute(sql).fetchall()
        out: List[StoredDocument] = []
        for doc_id, filename, sha, ref, builtin, parser_version, blob in rows:
            try:
                doc = _ungz(blob)
                if parser_version != PARSER_CACHE_VERSION:
                    if reparse_stale:
                        doc = self._reparse(doc_id, filename, ref)
                    else:
                        logger.warning("%s was parsed by parser version %s (current %s); run "
                                       "scripts/seed_database.py to re-parse.", doc_id, parser_version,
                                       PARSER_CACHE_VERSION)
            except Exception as exc:
                logger.warning("Skipping %s (%s): %s", doc_id, filename, exc)
                continue
            out.append(StoredDocument(doc_id, filename, sha, ref, doc, builtin=builtin))
        return out

    def _reparse(self, doc_id: str, filename: str, ref: str) -> CanonicalDocument:
        """The parser changed since this document was stored: parse the PDF again."""
        from src.api.corpus_store import PARSER_CACHE_VERSION, parse_pdf
        doc = self._parse_bytes(self.blobs.get(ref), filename, doc_id, parse_pdf)
        with self.conn() as c:
            c.execute("UPDATE cl_documents SET canonical_gz = %s, parser_version = %s WHERE doc_id = %s",
                      (_gz(doc), PARSER_CACHE_VERSION, doc_id))
        logger.info("Re-parsed %s with parser version %s", doc_id, PARSER_CACHE_VERSION)
        return doc

    @staticmethod
    def _parse_bytes(data: bytes, filename: str, doc_id: str, parse: ParseFn) -> CanonicalDocument:
        d = tempfile.mkdtemp(prefix="cl_ingest_")
        path = os.path.join(d, safe_name(filename))
        try:
            with open(path, "wb") as fh:
                fh.write(data)
            doc = parse(path, doc_id)
            # Parsed from a temporary file with a safe name: keep the original name.
            return doc.model_copy(update={"filename": filename}) if doc.filename != filename else doc
        finally:
            try:
                os.remove(path)
                os.rmdir(d)
            except OSError:
                pass

    def has_content(self, sha256: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM cl_documents WHERE sha256 = %s AND NOT hidden", (sha256,)).fetchone() is not None

    def add_document(self, filename: str, data: bytes, parse: ParseFn,
                     doc_id: Optional[str] = None, builtin: bool = False) -> StoredDocument:
        import hashlib
        from src.api.corpus_store import PARSER_CACHE_VERSION
        sha = hashlib.sha256(data).hexdigest()
        with self.conn() as c:
            row = c.execute("SELECT doc_id, filename, source_ref, builtin, hidden, canonical_gz FROM cl_documents "
                            "WHERE sha256 = %s", (sha,)).fetchone()
            if row is not None:
                if not row[4]:
                    raise UploadRejected(f"'{filename}' is already in the corpus (identical content).")
                # The same content was cleared or removed earlier: bring that one back.
                c.execute("UPDATE cl_documents SET hidden = FALSE WHERE doc_id = %s", (row[0],))
                self._bump(c)
                return StoredDocument(row[0], row[1], sha, row[2], _ungz(row[5]), builtin=row[3], revived=True)
            seq = int(c.execute("SELECT nextval('cl_doc_seq')").fetchone()[0])
        doc_id = doc_id or f"doc_{seq:02d}"
        doc = self._parse_bytes(data, filename, doc_id, parse)  # before storing anything
        ref = self.blobs.put(f"contracts/{safe_name(filename)}", data)
        import psycopg
        try:
            with self.conn() as c:
                c.execute(
                    "INSERT INTO cl_documents (doc_id, seq, filename, sha256, source_ref, builtin, parser_version, canonical_gz) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (doc_id, seq, filename, sha, ref, builtin, PARSER_CACHE_VERSION, _gz(doc)))
                self._bump(c)
        except psycopg.errors.UniqueViolation as exc:
            # Another instance stored the same content meanwhile.
            self._delete_blob_quietly(ref)
            raise UploadRejected(f"'{filename}' is already in the corpus (identical content).") from exc
        except Exception:
            self._delete_blob_quietly(ref)
            raise
        return StoredDocument(doc_id, filename, sha, ref, doc, builtin=builtin)

    def _delete_blob_quietly(self, ref: str) -> None:
        try:
            self.blobs.delete(ref)
        except Exception as exc:
            logger.warning("Could not delete stored file %s: %s", ref, exc)

    def remove_document(self, doc: StoredDocument, keep_texts: Optional[List[str]] = None) -> None:
        with self.conn() as c:
            if doc.builtin:
                c.execute("UPDATE cl_documents SET hidden = TRUE WHERE doc_id = %s", (doc.doc_id,))
                self._bump(c)
                return
            c.execute("DELETE FROM cl_documents WHERE doc_id = %s", (doc.doc_id,))
            self._bump(c)
        # Everything derived from an upload goes: the PDF and its embedding vectors.
        self._delete_blob_quietly(doc.source_ref)
        try:
            from src.retrieval.chunking import SectionAwareChunker
            from src.retrieval.neural_dense import embedding_key
            from src.env import env
            model = env("NVIDIA_EMBED_MODEL") or None
            texts = [ch.text for ch in SectionAwareChunker().chunk(doc.document)]
            keep = {embedding_key(t, model) for t in (keep_texts or [])}
            self.embedding_cache(model or "").forget([k for k in {embedding_key(t, model) for t in texts} if k not in keep])
        except Exception as exc:
            logger.warning("Could not remove embeddings of %s: %s", doc.doc_id, exc)

    def undo_add(self, doc: StoredDocument, keep_texts: Optional[List[str]] = None) -> None:
        if doc.revived:  # it existed (cleared) before this request: hide it again
            with self.conn() as c:
                c.execute("UPDATE cl_documents SET hidden = TRUE WHERE doc_id = %s", (doc.doc_id,))
                self._bump(c)
            return
        self.remove_document(doc, keep_texts=keep_texts)

    def clear(self, docs: List[StoredDocument]) -> None:
        with self.conn() as c:
            c.execute("UPDATE cl_documents SET hidden = TRUE WHERE NOT hidden")
            self._bump(c)

    def restore(self) -> None:
        with self.conn() as c:
            c.execute("UPDATE cl_documents SET hidden = FALSE WHERE hidden")
            self._bump(c)

    def embedding_cache(self, model: str) -> Optional[EmbeddingCache]:
        return PgEmbeddingCache(self)

    def counter_hit(self, key: str, window_seconds: int, limit: int) -> Optional[bool]:
        """Shared fixed-window counter in cl_rate. Rows are keyed by window length, so
        minute and day counters live side by side and expire separately."""
        window = max(1, int(window_seconds))
        bucket = int(time.time() // window)
        row_key = key if window == 60 else f"w{window}:{key}"  # minute rows keep their old keys
        with self.conn() as c:
            hits = c.execute(
                "INSERT INTO cl_rate (client_id, minute, hits) VALUES (%s, %s, 1) "
                "ON CONFLICT (client_id, minute) DO UPDATE SET hits = cl_rate.hits + 1 RETURNING hits",
                (row_key, bucket)).fetchone()[0]
            if random.random() < 0.02:  # keep the table small
                minute = int(time.time() // 60)
                day = int(time.time() // 86400)
                c.execute("DELETE FROM cl_rate WHERE (client_id NOT LIKE 'w%%:%%' AND minute < %s) "
                          "OR (client_id LIKE 'w86400:%%' AND minute < %s)", (minute - 5, day - 2))
        return int(hits) <= limit
