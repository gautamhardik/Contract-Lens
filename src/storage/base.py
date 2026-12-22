"""Where the corpus lives: the contract PDFs, their parsed form and their embeddings.

Two implementations:
- FileCorpusStore (default): PDFs in Data/raw and Data/uploads, parse cache on disk.
  Local development, tests and the Docker image.
- PostgresCorpusStore: Postgres (Neon) for the parsed documents, embeddings, corpus
  version and rate-limit counters; PDFs in Vercel Blob. Used when DATABASE_URL is set,
  e.g. on Vercel, where functions have no persistent disk and many instances run.

The API keeps one in-memory snapshot per process (indices, graph, agent) and rebuilds
it when the store's version changes, so every instance converges on the same corpus.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional

import numpy as np

from src.models.canonical import CanonicalDocument


class UploadRejected(ValueError):
    """An uploaded file that cannot be accepted (shown to the client as HTTP 422)."""


@dataclass
class StoredDocument:
    doc_id: str
    filename: str
    sha256: str
    source_ref: str          # file path (file store) or Blob pathname (Postgres store)
    document: CanonicalDocument
    builtin: bool = False
    revived: bool = False    # add_document brought back a cleared copy instead of adding


# parse(pdf_path, doc_id) -> CanonicalDocument
ParseFn = Callable[[str, str], CanonicalDocument]


class EmbeddingCache(ABC):
    """Vectors keyed by a hash of (model, chunk text)."""

    @abstractmethod
    def load(self, keys: Iterable[str]) -> Dict[str, np.ndarray]: ...

    @abstractmethod
    def save(self, vectors: Dict[str, np.ndarray]) -> None: ...

    @abstractmethod
    def forget(self, keys: Iterable[str]) -> int: ...

    def known(self, keys: Iterable[str]) -> set:
        """Which of `keys` have a vector, without transferring the vectors."""
        return set(self.load(keys))


class CorpusStore(ABC):
    kind: str = "abstract"
    # Version bookkeeping: how many times this process changed the version, and the
    # value after its latest change (lets the API tell its own changes from others').
    bump_count: int = 0
    last_bumped: Optional[int] = None
    # True when several processes share the store (serverless): background work is not
    # allowed and each instance must check the version to pick up others' changes.
    shared: bool = False

    @abstractmethod
    def version(self) -> int:
        """Changes whenever the set of active documents changes."""

    @abstractmethod
    def load_documents(self, max_docs: Optional[int] = None, reparse_stale: bool = False) -> List[StoredDocument]:
        """Active documents in id order."""

    @abstractmethod
    def has_content(self, sha256: str) -> bool:
        """True if an active document has exactly this content."""

    @abstractmethod
    def add_document(self, filename: str, data: bytes, parse: ParseFn,
                     doc_id: Optional[str] = None) -> StoredDocument:
        """Store a new PDF and its parse. Raises UploadRejected for duplicates and
        unreadable files; nothing is kept when parsing fails."""

    @abstractmethod
    def remove_document(self, doc: StoredDocument, keep_texts: Optional[List[str]] = None) -> None:
        """Remove for good: an upload is deleted with everything derived from it (its
        embeddings too, except those of chunk texts in `keep_texts`, which other
        documents still use); a built-in sample contract is hidden (restorable)."""

    def undo_add(self, doc: StoredDocument, keep_texts: Optional[List[str]] = None) -> None:
        """Roll back an add_document whose request failed later on."""
        self.remove_document(doc, keep_texts=keep_texts)

    @abstractmethod
    def clear(self, docs: List[StoredDocument]) -> None:
        """Hide every document (restorable)."""

    @abstractmethod
    def restore(self) -> None:
        """Undo clears and removals of built-in documents."""

    def embedding_cache(self, model: str) -> Optional[EmbeddingCache]:
        """Store-backed embedding cache, or None to use the on-disk default."""
        return None

    def rate_limit_hit(self, client_id: str, limit_per_minute: int) -> Optional[bool]:
        """Shared rate limiting: True/False, or None when the store does not do it."""
        return self.counter_hit(client_id, 60, limit_per_minute)

    def counter_hit(self, key: str, window_seconds: int, limit: int) -> Optional[bool]:
        """Count one hit on `key` in the current fixed window; True while within `limit`.
        None when the store does not keep shared counters (the caller counts in memory)."""
        return None
