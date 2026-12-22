"""Corpus kept on local disk: Data/raw (sample contracts) and Data/uploads.

This is the original behaviour (local development, tests, Docker). Document ids are
assigned in load order the first time (built-in contracts first, then uploads in the
order added) and then remembered: a saved answer or a shared link that names doc_19 must
never open a different contract because another one was deleted.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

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
        self._ids_lock = threading.Lock()

    # --- document ids ------------------------------------------------------
    @staticmethod
    def _ids_file() -> Path:
        return cs.state_dir() / "document_ids.json"

    def _known_ids(self) -> Dict[str, str]:
        """content hash -> document id, for this directory of built-in contracts."""
        try:
            data = json.loads(self._ids_file().read_text(encoding="utf-8"))
            return dict(data.get(str(cs.raw_dir().resolve())) or {})
        except FileNotFoundError:
            return {}
        except Exception as exc:
            logger.warning("Ignoring unreadable document ids: %s", exc)
            return {}

    def _remember_ids(self, ids: Dict[str, str]) -> None:
        path = self._ids_file()
        try:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            data[str(cs.raw_dir().resolve())] = ids
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:  # ids then follow load order, as before
            logger.warning("Could not save document ids: %s", exc)

    @staticmethod
    def _unused(ids: Dict[str, str]) -> str:
        numbers = [int(v[4:]) for v in ids.values() if v.startswith("doc_") and v[4:].isdigit()]
        return f"doc_{max(numbers, default=0) + 1:02d}"

    def _assign_ids(self) -> Tuple[Dict[str, str], Dict[Path, str]]:
        """Ids by content and by path for every contract on disk, also those a partial load
        leaves out: otherwise an upload could be given an id one of them needs later."""
        ids, assigned, used = self._known_ids(), {}, set()
        before = dict(ids)
        for p in cs.list_source_pdfs():
            key = cs.sha256_file(p)
            if key in ids and ids[key] in used:  # the same file twice under two names
                key = f"{key}:{p.name}"
            ids.setdefault(key, self._unused(ids))
            assigned[p] = ids[key]
            used.add(ids[key])
        if ids != before:
            self._remember_ids(ids)
        return ids, assigned

    def next_document_id(self, sha256: str) -> str:
        """The id for an upload: its old one when the same file comes back, else a new one."""
        with self._ids_lock:
            ids, _ = self._assign_ids()
            if sha256 not in ids:
                ids[sha256] = self._unused(ids)
                self._remember_ids(ids)
            return ids[sha256]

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
        with self._ids_lock:
            _, assigned = self._assign_ids()
        for idx, p in enumerate(paths, start=1):
            doc_id = assigned[p]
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
