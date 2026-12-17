"""Corpus kept on local disk: Data/raw (sample contracts) and Data/uploads.

This is the original behaviour (local development, tests, Docker). Document ids are
assigned in load order (built-in contracts first, then uploads in the order added).
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import List, Optional

from src.api import corpus_store as cs
from src.storage.base import CorpusStore, ParseFn, StoredDocument

logger = logging.getLogger("contractlens.storage")


class FileCorpusStore(CorpusStore):
    kind = "file"
    shared = False

    def __init__(self) -> None:
        self._version = 1
        self._lock = threading.Lock()
        self._active: set = set()  # content hashes of the loaded documents

    def _bump(self) -> None:
        with self._lock:
            self._version += 1
            self.bump_count += 1
            self.last_bumped = self._version

    def version(self) -> int:
        return self._version

    def load_documents(self, max_docs: Optional[int] = None, reparse_stale: bool = False) -> List[StoredDocument]:
        ingestor = cs.CorpusIngestor()
        out: List[StoredDocument] = []
        paths = cs.list_source_pdfs(max_docs=max_docs)
        for idx, p in enumerate(paths, start=1):
            doc_id = f"doc_{idx:02d}"
            try:
                doc, _ = ingestor.reconstruct(p, doc_id)
            except Exception as exc:
                logger.warning("[%d/%d] Skipping '%s' - failed to load: %s", idx, len(paths), p.name, exc)
                continue
            out.append(StoredDocument(doc_id, p.name, cs.sha256_file(p), str(p), doc,
                                      builtin=not cs.is_upload(p)))
        self._active = {d.sha256 for d in out}
        return out

    def has_content(self, sha256: str) -> bool:
        return sha256 in self._active

    def add_document(self, filename: str, data: bytes, parse: ParseFn,
                     doc_id: Optional[str] = None) -> StoredDocument:
        if not doc_id:
            raise ValueError("FileCorpusStore needs the document id from the caller.")
        import hashlib
        up = cs.uploads_dir()
        up.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(data).hexdigest()
        target = up / filename
        if target.exists():  # never overwrite a different contract with the same name
            target = up / f"{target.stem}_{digest[:8]}{target.suffix}"
        target.write_bytes(data)
        try:
            doc = parse(str(target), doc_id)
        except Exception:
            cs.purge_derived_data(target)
            target.unlink(missing_ok=True)
            raise
        cs.record_upload(target.name)
        self._active.add(digest)
        self._bump()
        return StoredDocument(doc_id, target.name, digest, str(target), doc, builtin=False)

    def remove_document(self, doc: StoredDocument, keep_texts: Optional[List[str]] = None) -> None:
        src = Path(doc.source_ref)
        cs.record_removal(src)
        if cs.is_upload(src):
            # An upload is deleted with its parsed text and embedding vectors.
            cs.purge_derived_data(src, doc.document, keep_texts=keep_texts)
            src.unlink(missing_ok=True)
        self._active.discard(doc.sha256)
        self._bump()

    def clear(self, docs: List[StoredDocument]) -> None:
        cs.record_clear([Path(d.source_ref) for d in docs])
        self._active.clear()
        self._bump()

    def restore(self) -> None:
        cs.restore_all()
        self._bump()
