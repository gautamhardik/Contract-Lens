"""Corpus storage: data paths, parsed-document cache and per-document ingestion.

Startup used to re-parse every PDF on every boot (~90-250 s for 18 contracts).
PDF reconstruction is the expensive step, so parsed CanonicalDocuments are cached
as JSON keyed by the PDF's SHA-256, the assigned document id and the parser
version. Intelligence, obligations and events are cheap (<1 s for the corpus)
and are always recomputed, so extractor fixes apply without clearing the cache.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.env import env, env_int
from src.ingestion.reconstructor import StructuralReconstructor
from src.ingestion.extractor import ContractIntelligenceExtractor
from src.ingestion.obligation_extractor import ObligationExtractor
from src.temporal.lifecycle import LifecycleEventEngine
from src.models.canonical import CanonicalDocument

logger = logging.getLogger("contractlens.corpus")

# Bump when reconstructor output changes so stale cache entries are ignored.
PARSER_CACHE_VERSION = "2"  # 2: header filter no longer drops "AMENDMENT"/"PAYMENT" titles


def data_dir() -> Path:
    return Path(env("CONTRACTLENS_DATA_DIR", "Data"))


def raw_dir() -> Path:
    return Path(env("CONTRACTLENS_RAW_DIR", str(data_dir() / "raw")))


def uploads_dir() -> Path:
    return Path(env("CONTRACTLENS_UPLOADS_DIR", str(data_dir() / "uploads")))


def cache_dir() -> Path:
    return Path(env("CONTRACTLENS_CACHE_DIR", str(data_dir() / "cache")))


def state_dir() -> Path:
    """Durable state kept next to the uploads, so one mounted volume covers the uploaded
    PDFs, their parse/embedding caches and the corpus manifest."""
    return uploads_dir() / ".state"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_upload(path: Path) -> bool:
    try:
        return path.resolve().parent == uploads_dir().resolve()
    except OSError:
        return False


# --- Corpus manifest -----------------------------------------------------------
# Records what a restart cannot infer from the files alone: the order uploads were
# added in (document ids follow it) and which built-in contracts were removed.

def _manifest_path() -> Path:
    return state_dir() / "manifest.json"


def load_manifest() -> Dict[str, List[str]]:
    manifest: Dict[str, List[str]] = {"upload_order": [], "removed_builtin": [], "hidden_uploads": []}
    try:
        data = json.loads(_manifest_path().read_text(encoding="utf-8"))
        for key in manifest:
            if isinstance(data.get(key), list):
                manifest[key] = [str(v) for v in data[key]]
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning("Ignoring unreadable corpus manifest: %s", exc)
    return manifest


def _save_manifest(manifest: Dict[str, List[str]]) -> None:
    try:
        path = _manifest_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:  # the corpus still works; only restart ordering is affected
        logger.warning("Could not write corpus manifest: %s", exc)


def record_upload(filename: str) -> None:
    manifest = load_manifest()
    if filename not in manifest["upload_order"]:
        manifest["upload_order"].append(filename)
        _save_manifest(manifest)


def record_removal(path: Path) -> None:
    """Remember a removed contract so a restart does not bring it back."""
    manifest = load_manifest()
    if is_upload(path):
        manifest["upload_order"] = [n for n in manifest["upload_order"] if n != path.name]
    elif path.exists():
        digest = sha256_file(path)
        if digest not in manifest["removed_builtin"]:
            manifest["removed_builtin"].append(digest)
    _save_manifest(manifest)


def record_clear(paths: List[Path]) -> None:
    """Remember that every loaded contract was cleared. No file is deleted: built-in
    contracts are marked removed and uploads are marked hidden, so `restore_all` can
    bring everything back."""
    manifest = load_manifest()
    for path in paths:
        if is_upload(path):
            if path.name not in manifest["hidden_uploads"]:
                manifest["hidden_uploads"].append(path.name)
        elif path.exists():
            digest = sha256_file(path)
            if digest not in manifest["removed_builtin"]:
                manifest["removed_builtin"].append(digest)
    _save_manifest(manifest)


def restore_all() -> None:
    """Undo removals and clears: every built-in contract and kept upload loads again."""
    manifest = load_manifest()
    manifest["removed_builtin"] = []
    manifest["hidden_uploads"] = []
    _save_manifest(manifest)


def list_source_pdfs(max_docs: Optional[int] = None) -> List[Path]:
    """Built-in corpus first (stable doc ids), then uploads in the order they were added.

    Duplicates by content are skipped, and so are built-in contracts that were removed.
    """
    manifest = load_manifest()
    removed = set(manifest["removed_builtin"])
    hidden = set(manifest["hidden_uploads"])
    order = {name: i for i, name in enumerate(manifest["upload_order"])}
    paths: List[Path] = []
    seen = set()
    for d, builtin in ((raw_dir(), True), (uploads_dir(), False)):
        if not d.exists():
            continue
        # Sort by plain filename (case-sensitive) so document ids are identical on every
        # OS; Path sorting is case-insensitive on Windows and produced different ids.
        pdfs = sorted(d.glob("*.pdf"), key=lambda q: q.name)
        if not builtin:
            pdfs.sort(key=lambda q: order.get(q.name, len(order)))
        for p in pdfs:
            if not builtin and p.name in hidden:
                continue
            digest = sha256_file(p)
            if digest in seen or (builtin and digest in removed):
                continue
            seen.add(digest)
            paths.append(p)
    return paths[:max_docs] if max_docs is not None else paths


from src.storage.base import UploadRejected  # noqa: E402  (re-exported for callers)

# Average characters per page below which a PDF is treated as scanned (no text layer).
MIN_CHARS_PER_PAGE = 30.0


def text_density(doc: CanonicalDocument) -> float:
    total = sum(len(blk.normalized_text) for pg in doc.pages for blk in pg.blocks)
    return total / max(1, doc.page_count)


def check_pdf_limits(path: Path) -> None:
    """Refuse PDFs that cannot be opened or are too large to parse in the request.

    Parsing happens in the API process, so an enormous page count would stall it.
    """
    import fitz  # PyMuPDF
    max_pages = env_int("CONTRACTLENS_MAX_UPLOAD_PAGES", 500)
    try:
        with fitz.open(str(path)) as doc:
            if doc.needs_pass:
                raise UploadRejected(f"'{path.name}' is password-protected.")
            pages = doc.page_count
    except UploadRejected:
        raise
    except Exception as exc:
        raise UploadRejected(f"'{path.name}' could not be opened as a PDF.") from exc
    if pages > max_pages:
        raise UploadRejected(f"'{path.name}' has {pages} pages; the limit is {max_pages}.")


def purge_derived_data(path: Path, document: Optional[CanonicalDocument] = None,
                       keep_texts: Optional[List[str]] = None) -> None:
    """Remove what was derived from an uploaded PDF: its parse cache and, when the
    parsed document is given, its embedding vectors. Call before deleting the PDF."""
    try:
        digest = sha256_file(path)
    except OSError:
        return
    for base in (cache_dir(), state_dir()):
        for f in base.glob(f"{digest[:32]}_*.json"):
            f.unlink(missing_ok=True)
    if document is None:
        return
    try:
        from src.retrieval.chunking import SectionAwareChunker
        from src.retrieval.local_dense import LocalEmbeddingRetriever
        from src.retrieval.neural_dense import NvidiaEmbeddingRetriever
        texts = [c.text for c in SectionAwareChunker().chunk(document)]
        # Vectors are cached per model: remove them for every backend that may hold some.
        for retriever in (NvidiaEmbeddingRetriever(api_key="-"), LocalEmbeddingRetriever()):
            retriever.forget(texts, keep_texts=keep_texts)
    except Exception as exc:
        logger.warning("Could not remove embeddings for %s: %s", path.name, exc)


@dataclass
class IngestedDocument:
    document: CanonicalDocument
    intelligence: Any
    obligations: List[Any] = field(default_factory=list)
    events: List[Any] = field(default_factory=list)
    source_path: Optional[Path] = None
    from_cache: bool = False


class CorpusIngestor:
    def __init__(self) -> None:
        self.reconstructor = StructuralReconstructor()
        self.extractor = ContractIntelligenceExtractor()
        self.obligation_extractor = ObligationExtractor()

    def _cache_path(self, digest: str, base: Optional[Path] = None) -> Path:
        return (base or cache_dir()) / f"{digest[:32]}_v{PARSER_CACHE_VERSION}.json"

    @staticmethod
    def _remap_doc_id(text: str, old_id: str, new_id: str) -> str:
        """Rewrite quoted ids (doc_NN and doc_NN_pXXX_bYY) when a cached parse is reused under a new id."""
        if old_id == new_id:
            return text
        return re.sub(rf'(?<=")({re.escape(old_id)})(?=["_])', new_id, text)

    def _read_cached(self, digest: str) -> Optional[str]:
        for base in (cache_dir(), state_dir()):
            cp = self._cache_path(digest, base)
            if cp.exists():
                return cp.read_text(encoding="utf-8")
        legacy = sorted(cache_dir().glob(f"{digest[:32]}_doc_*_v{PARSER_CACHE_VERSION}.json"))  # pre-rename files
        if legacy:
            return legacy[0].read_text(encoding="utf-8")
        return None

    def reconstruct(self, path: Path, doc_id: str) -> Tuple[CanonicalDocument, bool]:
        digest = sha256_file(path)
        cached = self._read_cached(digest)
        if cached is not None:
            try:
                m = re.search(r'"document_id"\s*:\s*"([^"]+)"', cached)
                if m:
                    cached = self._remap_doc_id(cached, m.group(1), doc_id)
                return CanonicalDocument.model_validate_json(cached), True
            except Exception as exc:  # corrupt or incompatible cache entry: re-parse
                logger.warning("Ignoring unreadable parse cache for %s: %s", path.name, exc)
        doc = self.reconstructor.reconstruct_document(str(path), document_id=doc_id)
        try:
            # Parses of uploads are kept with the uploads so they survive a redeploy.
            cp = self._cache_path(digest, state_dir() if is_upload(path) else None)
            cp.parent.mkdir(parents=True, exist_ok=True)
            tmp = cp.with_suffix(".tmp")
            tmp.write_text(doc.model_dump_json(), encoding="utf-8")
            tmp.replace(cp)
        except Exception as exc:  # cache is an optimisation; never fail ingestion on it
            logger.warning("Could not write parse cache for %s: %s", path.name, exc)
        return doc, False

    def ingest(self, path: Path, doc_id: str) -> IngestedDocument:
        doc, from_cache = self.reconstruct(path, doc_id)
        ing = self.analyze(doc)
        ing.source_path, ing.from_cache = path, from_cache
        return ing

    def analyze(self, doc: CanonicalDocument) -> IngestedDocument:
        """Extraction on an already parsed document (fast; always recomputed)."""
        intel = self.extractor.extract(doc)
        obs = self.obligation_extractor.extract_obligations(doc, intel)
        evts = LifecycleEventEngine.generate_lifecycle_events(doc, intel, obs)
        return IngestedDocument(doc, intel, obs, evts)

    def write_cache(self, path: Path, doc: CanonicalDocument) -> None:
        """Replace the parse cache entry of `path` (used after OCR)."""
        try:
            cp = self._cache_path(sha256_file(path), state_dir() if is_upload(path) else None)
            cp.parent.mkdir(parents=True, exist_ok=True)
            tmp = cp.with_suffix(".tmp")
            tmp.write_text(doc.model_dump_json(), encoding="utf-8")
            tmp.replace(cp)
        except Exception as exc:
            logger.warning("Could not write parse cache for %s: %s", path.name, exc)


def parse_pdf(path: str, doc_id: str, use_cache: Optional[bool] = None) -> CanonicalDocument:
    """Parse a PDF; scanned pages are read with the configured free OCR service.

    The on-disk parse cache is used by default only with the file store (a serverless
    function's disk is read-only and temporary). Raises UploadRejected when the PDF has
    no text and OCR is unavailable or fails.
    """
    from src.ingestion import ocr
    if use_cache is None:
        from src.storage import get_store
        use_cache = not get_store().shared
    ingestor = CorpusIngestor()
    p = Path(path)
    if use_cache:
        doc, _ = ingestor.reconstruct(p, doc_id)
    else:
        doc = ingestor.reconstructor.reconstruct_document(str(p), document_id=doc_id)
    if text_density(doc) >= MIN_CHARS_PER_PAGE:
        return doc
    provider = ocr.get_provider()
    if provider is None:
        raise UploadRejected(
            f"'{p.name}' appears to be scanned (no text layer) and no OCR service is configured "
            "(set OCR_SPACE_API_KEY or OCR_PROVIDER=nvidia).")
    ocr_path = ocr.add_text_layer(p, provider)
    try:
        doc = ingestor.reconstructor.reconstruct_document(str(ocr_path), document_id=doc_id)
        doc = doc.model_copy(update={"filename": p.name})
    finally:
        Path(ocr_path).unlink(missing_ok=True)
    if text_density(doc) < MIN_CHARS_PER_PAGE:
        raise UploadRejected(f"OCR found too little text in '{p.name}'.")
    if use_cache:
        ingestor.write_cache(p, doc)
    return doc
