"""Neural dense retrieval with NVIDIA NIM embeddings and an on-disk vector cache.

Replaces LSA (TF-IDF + SVD) as the dense half of hybrid retrieval when an
NVIDIA key is configured. Passage vectors are cached by SHA-256 of
(model, text), so restarts and re-indexing cost no API calls for unchanged
chunks. If the embedding API fails at index time the caller falls back to LSA.

Environment:
- NVIDIA_EMBED_MODEL   default nvidia/nemotron-3.5-embed-1b
"""

from __future__ import annotations

import re
import hashlib
import threading
import json
import logging
import os

from src.env import env, env_int
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from src.models.chunk import RetrievalChunk
from src.retrieval.dense import BaseDenseRetriever

logger = logging.getLogger("contractlens.embeddings")

DEFAULT_EMBED_MODEL = "nvidia/nemotron-3.5-embed-1b"
ENDPOINT = "https://integrate.api.nvidia.com/v1/embeddings"


def _is_outage(detail: str) -> bool:
    """NVIDIA's hosted functions report their own outages as HTTP 400 ("DEGRADED function
    cannot be invoked"). Such a 400 is an outage, not a refusal of this input."""
    low = (detail or "").lower()
    return any(k in low for k in ("degraded", "cannot be invoked", "not available", "unavailable",
                                  "no instances", "timed out", "overloaded", "try again"))


class EmbeddingUnavailableError(RuntimeError):
    """The embeddings endpoint gave no vector.

    `transient` is True for outages, timeouts and rate limits (worth trying again later)
    and False when the endpoint refused this particular input.
    """

    def __init__(self, message: str = "", transient: bool = False):
        super().__init__(message)
        self.transient = transient


def embedding_key(text: str, model: Optional[str] = None) -> str:
    """Cache key of a chunk's vector: hash of (model, text)."""
    m = model or env("NVIDIA_EMBED_MODEL", DEFAULT_EMBED_MODEL)
    return hashlib.sha256(f"{m}\n{text}".encode("utf-8")).hexdigest()[:32]


class NvidiaEmbeddingRetriever(BaseDenseRetriever):
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None,
                 cache_dir: Optional[Path] = None, batch_size: int = 32, timeout: float = 60.0,
                 store_cache: Any = None):
        self.api_key = api_key or os.environ.get("NVIDIA_API_KEY", "")
        self.model = model or env("NVIDIA_EMBED_MODEL", DEFAULT_EMBED_MODEL)
        # A shared store (Postgres) keeps the vectors when one is configured; otherwise
        # they live in an .npz file in the cache directory.
        if store_cache is None and cache_dir is None:
            try:
                from src.storage import get_store
                store_cache = get_store().embedding_cache(self.model)
            except Exception as exc:
                logger.warning("No store embedding cache (%s); using the file cache.", exc)
        self.store_cache = store_cache
        from src.api.corpus_store import cache_dir as _cache_dir, state_dir, uploads_dir
        self.cache_dir = Path(cache_dir or _cache_dir())
        # With uploads present, vectors are also kept next to them: that directory is the
        # one mounted as a volume, so a redeploy does not re-embed uploaded contracts.
        self.durable_dir: Optional[Path] = None
        if cache_dir is None and uploads_dir().exists() and any(uploads_dir().glob("*.pdf")):
            self.durable_dir = state_dir()
        self.batch_size = batch_size
        self.timeout = timeout
        self.chunks: List[RetrievalChunk] = []
        self.matrix: Optional[np.ndarray] = None
        self._query_cache: Dict[str, np.ndarray] = {}
        self._query_lock = threading.Lock()

    # --- API ---------------------------------------------------------------
    def _embed(self, texts: List[str], input_type: str) -> np.ndarray:
        if not self.api_key:
            raise EmbeddingUnavailableError("NVIDIA_API_KEY not configured")
        payload = {"model": self.model, "input": texts, "input_type": input_type,
                   "encoding_format": "float", "truncate": "END"}
        req = urllib.request.Request(
            ENDPOINT, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        from src.rag import resilience
        attempts = max(1, env_int("NVIDIA_MAX_ATTEMPTS", 3))
        data = None
        for attempt in range(1, attempts + 1):
            try:
                resilience.embedding_breaker.before_call()
                try:
                    timeout = resilience.call_timeout(self.timeout)
                except resilience.DeadlineExceeded:
                    resilience.embedding_breaker.release_trial()
                    raise
            except (resilience.CircuitOpenError, resilience.DeadlineExceeded) as e:
                self._metric("skipped", 0.0)
                raise EmbeddingUnavailableError(str(e)) from e
            t0 = time.perf_counter()
            retry_after = None
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                resilience.embedding_breaker.record_success()
                break
            except urllib.error.HTTPError as e:
                self._metric(f"http_{e.code}", time.perf_counter() - t0)
                detail = e.read().decode("utf-8", errors="ignore")[:200]
                if e.code not in resilience.RETRYABLE_STATUS and not _is_outage(detail):
                    # The endpoint answered but refused this input (for example a passage
                    # it cannot embed): not a sign that the service is down.
                    resilience.embedding_breaker.record_success()
                    raise EmbeddingUnavailableError(f"HTTP {e.code}: {detail}") from e
                resilience.embedding_breaker.record_failure()
                error = EmbeddingUnavailableError(f"HTTP {e.code}: {detail}", transient=True)
                retry_after = resilience.parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
            except Exception as e:
                self._metric("error", time.perf_counter() - t0)
                resilience.embedding_breaker.record_failure()
                error = EmbeddingUnavailableError(f"{type(e).__name__}: {e}", transient=True)
            if attempt == attempts or not resilience.sleep_within_budget(resilience.backoff_delay(attempt, retry_after)):
                raise error
        self._metric("ok", time.perf_counter() - t0)
        vecs = [d["embedding"] for d in sorted(data["data"], key=lambda d: d.get("index", 0))]
        arr = np.asarray(vecs, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        return arr / np.where(norms == 0, 1.0, norms)

    def _metric(self, outcome: str, seconds: float) -> None:
        try:
            from src.api.observability import metrics
            metrics.inc("contractlens_embedding_calls_total", model=self.model, outcome=outcome)
            metrics.observe("contractlens_embedding_latency_seconds", seconds)
        except Exception:
            pass

    # --- cache -------------------------------------------------------------
    def _cache_file(self) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", self.model)  # "engine:org/model" -> a valid filename
        return self.cache_dir / f"embeddings_{safe}.npz"

    def _key(self, text: str) -> str:
        return embedding_key(text, self.model)

    def _cache_files(self) -> List[Path]:
        """Primary cache first, then the durable copy kept with the uploads (if any)."""
        files = [self._cache_file()]
        if self.durable_dir is not None:
            files.append(self.durable_dir / self._cache_file().name)
        return files

    def _load_cache(self, keys: Optional[List[str]] = None) -> Dict[str, np.ndarray]:
        if self.store_cache is not None:
            return self.store_cache.load(keys or [])
        cache: Dict[str, np.ndarray] = {}
        for f in self._cache_files():
            if not f.exists():
                continue
            try:
                with np.load(f, allow_pickle=False) as z:
                    cache.update(zip(z["keys"].tolist(), z["vecs"]))
            except Exception as e:
                logger.warning("Ignoring unreadable embedding cache %s: %s", f, e)
        return cache

    def _save_cache(self, cache: Dict[str, np.ndarray], new_keys: Optional[set] = None) -> None:
        if not cache:
            return
        if self.store_cache is not None:
            self.store_cache.save({k: cache[k] for k in (new_keys if new_keys is not None else cache)})
            return
        keys = np.array(list(cache.keys()))
        vecs = np.stack(list(cache.values())).astype(np.float32)
        for f in self._cache_files():
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(".tmp.npz")
                np.savez(tmp, keys=keys, vecs=vecs)
                tmp.replace(f)
            except Exception as e:  # a read-only location must not fail indexing
                logger.warning("Could not write embedding cache %s: %s", f, e)

    def forget(self, texts: List[str], keep_texts: Optional[List[str]] = None) -> int:
        """Delete the cached vectors of `texts` (except any still used by `keep_texts`)
        from every cache file, including the durable copy next to the uploads."""
        from src.api.corpus_store import state_dir
        drop = {self._key(t) for t in texts} - {self._key(t) for t in (keep_texts or [])}
        if not drop:
            return 0
        if self.store_cache is not None:
            self._clear_query_cache()
            return self.store_cache.forget(drop)
        removed = 0
        files = {self._cache_file(), state_dir() / self._cache_file().name}
        for f in files:
            if not f.exists():
                continue
            try:
                with np.load(f, allow_pickle=False) as z:
                    keys, vecs = z["keys"].tolist(), z["vecs"]
                keep = [i for i, k in enumerate(keys) if k not in drop]
                removed += len(keys) - len(keep)
                if len(keep) == len(keys):
                    continue
                if not keep:
                    f.unlink()
                    continue
                tmp = f.with_suffix(".tmp.npz")
                np.savez(tmp, keys=np.array([keys[i] for i in keep]), vecs=vecs[keep])
                tmp.replace(f)
            except Exception as e:
                logger.warning("Could not prune embedding cache %s: %s", f, e)
        self._clear_query_cache()
        return removed

    def missing_count(self, chunks: List[RetrievalChunk]) -> int:
        """How many of these chunks still need an API call (0 = index() will be instant)."""
        keys = [self._key(c.text) for c in chunks]
        if self.store_cache is not None:
            known = self.store_cache.known(keys)  # keys only: no vector transfer
            return sum(1 for k in keys if k not in known)
        cache = self._load_cache(keys)
        return sum(1 for k in keys if k not in cache)

    # --- BaseDenseRetriever -----------------------------------------------
    def index(self, chunks: List[RetrievalChunk]) -> None:
        # Build into locals and publish chunks and matrix together at the end, so a
        # concurrent retrieve() never pairs new chunks with an old matrix.
        new_chunks = list(chunks)
        if not new_chunks:
            self.chunks, self.matrix = new_chunks, np.empty((0, 1), dtype=np.float32)
            self._clear_query_cache()
            return
        keys = [self._key(c.text) for c in new_chunks]
        cache = self._load_cache(keys)
        missing = [i for i, k in enumerate(keys) if k not in cache]
        fresh: set = set()
        self.rejected_chunks = 0
        if missing:
            logger.info("Embedding %d new chunks with %s", len(missing), self.model)
            for start in range(0, len(missing), self.batch_size):
                idxs = missing[start:start + self.batch_size]
                try:
                    vecs = self._embed([self._clean(new_chunks[i].text) for i in idxs], "passage")
                    for i, v in zip(idxs, vecs):
                        cache[keys[i]] = v
                        fresh.add(keys[i])
                except EmbeddingUnavailableError as e:
                    if e.transient or ("422" not in str(e) and "400" not in str(e)):
                        self._save_cache(cache, fresh)  # keep what was embedded so far
                        raise  # outage / auth problem: let the caller fall back to LSA
                    # One input was refused (the provider's content filter flags some
                    # ordinary legal clauses). Embed the batch one by one instead.
                    refused = []
                    for i in idxs:
                        vec = self._embed_one_tolerant(new_chunks[i])
                        cache[keys[i]] = vec
                        fresh.add(keys[i])
                        if not np.any(vec):
                            refused.append(keys[i])
                    # A content filter refuses the odd passage, never most of a batch. If
                    # most were "refused", the service is failing: keep nothing for them,
                    # so they are embedded again once it recovers.
                    if len(idxs) >= 4 and len(refused) > len(idxs) // 2:
                        for k in refused:
                            cache.pop(k, None)
                            fresh.discard(k)
                        self._save_cache(cache, fresh)
                        raise EmbeddingUnavailableError(
                            f"{len(refused)} of {len(idxs)} passages refused in one batch: treating it as an outage",
                            transient=True)
                if (start // self.batch_size) % 10 == 9:
                    self._save_cache(cache, fresh)  # keep progress if the process stops part-way
            self._save_cache(cache, fresh)
        self.chunks, self.matrix = new_chunks, np.stack([cache[k] for k in keys]).astype(np.float32)
        self._clear_query_cache()
        self.rejected_chunks = int(sum(1 for k in keys if not np.any(cache[k])))
        if self.rejected_chunks:
            logger.warning("%d chunks have no embedding (provider refused them); BM25 still covers them.", self.rejected_chunks)

    @staticmethod
    def _clean(text: str) -> str:
        t = " ".join((text or "").split())[:6000]
        return t or "."

    def _embed_one_tolerant(self, chunk: RetrievalChunk) -> np.ndarray:
        """Embed one chunk the provider refused in a batch; zeros if it refuses it alone.

        Only a refusal of the input itself ends in the zero vector (which is cached, so
        it is not retried on every start). An outage or rate limit is raised instead:
        caching zeros for it would leave the chunk unsearchable for good.
        """
        text = self._clean(chunk.text)
        try:
            return self._embed([text], "passage")[0]
        except EmbeddingUnavailableError as e:
            if e.transient:
                raise
        halves = [text[: len(text) // 2], text[len(text) // 2:]]
        vecs = []
        for h in halves:
            try:
                vecs.append(self._embed([h or "."], "passage")[0])
            except EmbeddingUnavailableError as e:
                if e.transient:
                    raise
                continue
        if vecs:
            v = np.mean(vecs, axis=0)
            return (v / (np.linalg.norm(v) or 1.0)).astype(np.float32)
        try:
            from src.api.observability import metrics
            metrics.inc("contractlens_embedding_rejected_chunks_total")
        except Exception:
            pass
        dim = self.matrix.shape[1] if self.matrix is not None and self.matrix.ndim == 2 and self.matrix.shape[1] > 1 else 2048
        return np.zeros(dim, dtype=np.float32)  # cached, so it is not retried every start

    def _clear_query_cache(self) -> None:
        with self._query_lock:
            self._query_cache.clear()

    def _query_vec(self, query: str) -> np.ndarray:
        q = " ".join(query.split())
        with self._query_lock:
            hit = self._query_cache.get(q)
        if hit is not None:
            return hit
        vec = self._embed([q], "query")[0]  # network call outside the lock
        with self._query_lock:
            if len(self._query_cache) > 512:
                self._query_cache.pop(next(iter(self._query_cache)))
            self._query_cache[q] = vec
        return vec

    def retrieve(self, query: str, top_k: int = 10,
                 filter_doc_ids: Optional[List[str]] = None) -> List[Tuple[RetrievalChunk, float]]:
        chunks, matrix = self.chunks, self.matrix  # one consistent snapshot
        if not chunks or matrix is None or len(chunks) != matrix.shape[0] or not query or not query.strip():
            return []
        try:
            qv = self._query_vec(query)
        except EmbeddingUnavailableError as e:
            logger.warning("Query embedding failed; dense retrieval skipped for this query: %s", e)
            return []
        scores = matrix @ qv
        allowed = set(filter_doc_ids) if filter_doc_ids else None
        order = np.argsort(-scores)
        out: List[Tuple[RetrievalChunk, float]] = []
        for i in order:
            c = chunks[int(i)]
            if allowed and c.document_id not in allowed:
                continue
            out.append((c, float(scores[int(i)])))
            if len(out) >= top_k:
                break
        return out
