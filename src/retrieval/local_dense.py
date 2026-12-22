"""Embeddings computed inside the app with a small open model: no API, no quota.

Opt-in with CONTRACTLENS_DENSE=local (pip install -r requirements-local-embeddings.txt). Vectors are cached exactly like the NVIDIA ones (per model,
in the .npz file or the Postgres store), so a contract is embedded once.

CONTRACTLENS_LOCAL_EMBED_MODEL picks the model as "<engine>:<model id>":
- fastembed:BAAI/bge-small-en-v1.5      (ONNX transformer, 384 dims, ~67 MB)
- model2vec:minishlab/potion-retrieval-32M  (static embeddings, no ONNX runtime)
Model files are downloaded once from the Hugging Face Hub into
CONTRACTLENS_MODEL_DIR (default <cache dir>/models).
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from src.env import env
from src.retrieval.neural_dense import EmbeddingUnavailableError, NvidiaEmbeddingRetriever

logger = logging.getLogger("contractlens.embeddings")

DEFAULT_LOCAL_MODEL = "fastembed:BAAI/bge-small-en-v1.5"
_engines: Dict[str, Any] = {}
_engine_lock = threading.Lock()


def local_model_spec() -> str:
    return env("CONTRACTLENS_LOCAL_EMBED_MODEL", DEFAULT_LOCAL_MODEL)


def model_dir() -> Path:
    """Where model files are kept. On Vercel only /tmp is writable: the model is
    fetched there on a cold start (about 67 MB for bge-small, a few seconds)."""
    explicit = env("CONTRACTLENS_MODEL_DIR")
    if explicit:
        return Path(explicit)
    if os.environ.get("VERCEL"):
        import tempfile
        return Path(tempfile.gettempdir()) / "contractlens-models"
    from src.api.corpus_store import cache_dir
    return Path(cache_dir()) / "models"


def local_embeddings_available() -> bool:
    engine = local_model_spec().split(":", 1)[0]
    try:
        __import__("fastembed" if engine == "fastembed" else "model2vec")
        return True
    except Exception:
        return False


def _load(spec: str) -> Any:
    with _engine_lock:
        if spec in _engines:
            return _engines[spec]
        engine, _, name = spec.partition(":")
        target = model_dir()
        target.mkdir(parents=True, exist_ok=True)
        try:
            if engine == "fastembed":
                from fastembed import TextEmbedding
                model = TextEmbedding(model_name=name, cache_dir=str(target), threads=None)
            elif engine == "model2vec":
                from huggingface_hub import snapshot_download
                from model2vec import StaticModel
                # the weights and tokenizer only (the repositories also carry ONNX copies)
                path = snapshot_download(name, cache_dir=str(target),
                                         allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model"])
                model = StaticModel.from_pretrained(path)
            else:
                raise ValueError(f"unknown embedding engine '{engine}'")
        except Exception as exc:
            raise EmbeddingUnavailableError(f"local embedding model {spec} could not load: {exc}") from exc
        logger.info("Loaded local embedding model %s", spec)
        _engines[spec] = model
        return model


class LocalEmbeddingRetriever(NvidiaEmbeddingRetriever):
    """Same caching, indexing and search as the NVIDIA retriever; vectors made locally."""

    def __init__(self, model: Optional[str] = None, cache_dir: Optional[Path] = None,
                 batch_size: int = 64, store_cache: Any = None):
        spec = model or local_model_spec()
        super().__init__(api_key="local", model=spec, cache_dir=cache_dir, batch_size=batch_size,
                         store_cache=store_cache)

    def _embed(self, texts: List[str], input_type: str) -> np.ndarray:
        model = _load(self.model)
        engine = self.model.split(":", 1)[0]
        if engine == "fastembed":
            gen = model.query_embed(texts) if input_type == "query" else model.passage_embed(texts)
            vecs = np.asarray(list(gen), dtype=np.float32)
        else:
            vecs = np.asarray(model.encode(texts), dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs / np.where(norms == 0, 1.0, norms)  # cosine scores via dot product

    def _metric(self, outcome: str, seconds: float) -> None:  # no API calls to count
        return None


def neural_backend() -> Optional[str]:
    """Which embedding backend to use: "local", "nvidia" or None (LSA).

    CONTRACTLENS_DENSE: auto (default: NVIDIA when NVIDIA_API_KEY is set, else LSA),
    local (the in-app model; LSA if its library is missing), nvidia, or lsa.

    The local model is opt-in: on 102 unseen CUAD contracts neither bge-small nor
    potion-retrieval-32M beat BM25 + LSA (MRR 0.584 / 0.565 vs 0.601; 2026-12-22,
    experiments/evaluation/retrieval_local_*.json)."""
    mode = env("CONTRACTLENS_DENSE", "auto").lower()
    if mode in ("lsa", "off", "none"):
        return None
    if mode == "local":
        return "local" if local_embeddings_available() else None
    if mode == "nvidia":
        return "nvidia" if env("NVIDIA_API_KEY") else None
    return "nvidia" if env("NVIDIA_API_KEY") else None


def make_neural_retriever(kind: Optional[str] = None, **kwargs: Any) -> NvidiaEmbeddingRetriever:
    kind = kind or neural_backend()
    if kind == "local":
        return LocalEmbeddingRetriever(**kwargs)
    if kind == "nvidia":
        return NvidiaEmbeddingRetriever(**kwargs)
    raise EmbeddingUnavailableError("no neural embedding backend configured")
