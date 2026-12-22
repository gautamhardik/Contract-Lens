"""Answers saved across restarts, and only while nothing that shaped them changed."""
from types import SimpleNamespace

from src.api import answer_cache


def _doc(text="Either party may terminate."):
    return SimpleNamespace(document_id="d1", filename="a.pdf",
                           get_all_blocks=lambda: [SimpleNamespace(raw_text=text)])


def test_saved_answers_come_back_for_the_same_corpus_only(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTRACTLENS_CACHE_DIR", str(tmp_path))
    mark = answer_cache.fingerprint([_doc()])
    answer_cache.save(mark, {"d1::q": {"answer": "yes"}})
    assert answer_cache.load(answer_cache.fingerprint([_doc()])) == {"d1::q": {"answer": "yes"}}
    assert answer_cache.load(answer_cache.fingerprint([_doc("Changed text.")])) == {}


def test_changed_settings_drop_saved_answers_but_keys_do_not_matter(monkeypatch):
    before = answer_cache.fingerprint([_doc()])
    monkeypatch.setenv("NVIDIA_API_KEY", "another-key")
    assert answer_cache.fingerprint([_doc()]) == before
    monkeypatch.setenv("NVIDIA_MODEL_NAME", "other/model")
    assert answer_cache.fingerprint([_doc()]) != before


def test_damaged_file_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTRACTLENS_CACHE_DIR", str(tmp_path))
    (tmp_path / "answers.json").write_text("{not json", encoding="utf-8")
    assert answer_cache.load("x") == {}
