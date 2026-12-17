"""Corpus storage backends (see src/storage/base.py)."""
from __future__ import annotations

import threading
from typing import Optional

from src.env import env
from src.storage.base import CorpusStore, EmbeddingCache, StoredDocument, UploadRejected

_store: Optional[CorpusStore] = None
_lock = threading.Lock()


def database_url() -> str:
    # Neon's Vercel integration sets DATABASE_URL (pooled) and POSTGRES_URL.
    return env("DATABASE_URL") or env("POSTGRES_URL")


def get_store() -> CorpusStore:
    """Postgres + Blob when a database URL is configured, else local files."""
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                url = database_url()
                if url:
                    from src.storage.postgres_store import PostgresCorpusStore
                    _store = PostgresCorpusStore(url)
                else:
                    from src.storage.file_store import FileCorpusStore
                    _store = FileCorpusStore()
    return _store


def set_store(store: Optional[CorpusStore]) -> None:
    """Replace the process-wide store (tests; None re-reads the environment)."""
    global _store
    with _lock:
        _store = store


__all__ = ["CorpusStore", "EmbeddingCache", "StoredDocument", "UploadRejected", "get_store", "set_store", "database_url"]
