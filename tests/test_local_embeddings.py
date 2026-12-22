"""The in-app embedding model: backend choice, caching, and search (no download here)."""
import numpy as np
import pytest

from src.retrieval import local_dense
from src.retrieval.local_dense import LocalEmbeddingRetriever, make_neural_retriever, neural_backend
from src.retrieval.neural_dense import NvidiaEmbeddingRetriever


@pytest.mark.parametrize("mode, has_local, has_key, expected", [
    ("auto", True, True, "nvidia"), ("auto", False, True, "nvidia"), ("auto", True, False, None),
    ("nvidia", True, True, "nvidia"), ("local", True, False, "local"), ("local", False, True, None),
    ("lsa", True, True, None),
])
def test_backend_choice(monkeypatch, mode, has_local, has_key, expected):
    monkeypatch.setenv("CONTRACTLENS_DENSE", mode)
    monkeypatch.setenv("NVIDIA_API_KEY", "k" if has_key else "")
    monkeypatch.setattr(local_dense, "local_embeddings_available", lambda: has_local)
    assert neural_backend() == expected


class FakeModel:
    """Bag-of-words vectors over a tiny vocabulary: enough to test ranking and caching."""
    VOCAB = ["terminate", "notice", "law", "california", "payment", "invoice"]

    def __init__(self):
        self.calls = 0

    def encode(self, texts):
        self.calls += 1
        return np.array([[t.lower().count(w) for w in self.VOCAB] for t in texts], dtype=float) + 1e-3


def test_local_retriever_ranks_caches_and_filters(monkeypatch, tmp_path):
    from tests.test_adaptive_retrieval import make_test_chunk
    fake = FakeModel()
    monkeypatch.setattr(local_dense, "_load", lambda spec: fake)
    chunks = [make_test_chunk("a", "d1", "Either party may terminate on sixty days notice."),
              make_test_chunk("b", "d1", "This Agreement is governed by California law."),
              make_test_chunk("c", "d2", "Payment is due thirty days after invoice.")]
    r = LocalEmbeddingRetriever(model="model2vec:fake/model", cache_dir=tmp_path)
    r.index(chunks)
    assert r.retrieve("How much notice to terminate?", top_k=1)[0][0].chunk_id == "a"
    assert r.retrieve("payment invoice", top_k=1, filter_doc_ids=["d1"])[0][0].document_id == "d1"
    calls = fake.calls
    r2 = LocalEmbeddingRetriever(model="model2vec:fake/model", cache_dir=tmp_path)
    r2.index(chunks)  # every vector comes from the cache
    assert fake.calls == calls
    assert np.allclose(np.linalg.norm(r2.matrix, axis=1), 1.0)


def test_factory_builds_the_chosen_backend(monkeypatch, tmp_path):
    assert isinstance(make_neural_retriever("local", cache_dir=tmp_path), LocalEmbeddingRetriever)
    assert type(make_neural_retriever("nvidia", cache_dir=tmp_path)) is NvidiaEmbeddingRetriever


def test_model_dir_is_writable_tmp_on_vercel(monkeypatch):
    import tempfile
    monkeypatch.delenv("CONTRACTLENS_MODEL_DIR", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    assert str(local_dense.model_dir()).startswith(tempfile.gettempdir())
    monkeypatch.setenv("CONTRACTLENS_MODEL_DIR", "/x/models")
    assert local_dense.model_dir().as_posix().endswith("/x/models")
