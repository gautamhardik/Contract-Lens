"""Keyword search matches word forms: a question with "governs" finds "Governing Law"."""
import pytest

from src.retrieval.lexical import BM25Retriever, stem, tokenize


@pytest.mark.parametrize("forms", [
    ("governs", "governed", "governing", "govern"),
    ("terminate", "terminated", "termination", "terminating"),
    ("indemnify", "indemnified", "indemnification", "indemnifies"),
    ("parties", "party"),
    ("transferred", "transfer"),
    ("notice", "notices"),
])
def test_word_forms_share_a_stem(forms):
    assert len({stem(w) for w in forms}) == 1


@pytest.mark.parametrize("token", ["30", "$1,000", "10.1", "days", "law", "process", "business", "status"])
def test_short_words_numbers_and_ss_us_endings_are_kept(token):
    assert stem(token) == token


def test_switch_off_keeps_raw_tokens():
    assert tokenize("Governing Contracts", stem_words=False) == ["governing", "contracts"]
    assert tokenize("Governing Contracts", stem_words=True) == ["govern", "contract"]


def test_governs_question_finds_governing_law_clause():
    from tests.test_adaptive_retrieval import make_test_chunk
    chunks = [make_test_chunk("a", "d", "Audit rights. Supplier shall keep records for three years."),
              make_test_chunk("b", "d", "Governing Law. This Agreement shall be construed under the laws of California."),
              make_test_chunk("c", "d", "Warranties. Products shall be free from defects in law and fact.")]
    top = BM25Retriever(chunks, stem_words=True).retrieve("Which state governs?", top_k=1)
    assert top and top[0][0].chunk_id == "b"
    assert BM25Retriever(chunks, stem_words=False).retrieve("Which state governs?", top_k=1) == []


def _hybrid(chunks):
    from src.retrieval.dense import LSADenseRetriever
    from src.retrieval.fusion import HybridRRFRetriever
    dense = LSADenseRetriever(n_components=2, random_state=42)
    dense.index(chunks)
    return HybridRRFRetriever(lexical_retriever=BM25Retriever(chunks), dense_retriever=dense, rrf_k=60)


def _named_chunks():
    from tests.test_adaptive_retrieval import make_test_chunk
    chunks = [make_test_chunk("a", "d1", "Spare Backup will provide Spare Backup services to Spare Backup users."),
              make_test_chunk("b", "d1", "Either party may terminate on sixty days prior written notice."),
              make_test_chunk("c", "d2", "Unrelated contract text about delivery.")]
    for c in chunks[:2]:
        c.provenance.filename = "Spare Backup - HP Services Agreement.pdf"
    return chunks


def test_scoped_search_can_drop_the_contracts_own_name(monkeypatch):
    monkeypatch.setenv("CONTRACTLENS_SCOPED_QUERY_NAMES", "on")
    h = _hybrid(_named_chunks())
    q = "How much notice does Spare Backup need to terminate?"
    assert h._drop_scope_names(q, ["d1"]) == "How much notice does need to terminate?"
    assert h._drop_scope_names(q, None) == q  # unscoped: names pick the contract, keep them
    assert h._drop_scope_names("Spare Backup", ["d1"]) == "Spare Backup"  # nothing would remain
    assert h.retrieve(q, top_k=1, filter_doc_ids=["d1"])[0][0].chunk_id == "b"


def test_lowercase_words_and_off_switch_are_respected(monkeypatch):
    h = _hybrid(_named_chunks())
    monkeypatch.setenv("CONTRACTLENS_SCOPED_QUERY_NAMES", "on")
    assert h._drop_scope_names("which services are included?", ["d1"]) == "which services are included?"
    seen = []
    real = h.lexical_retriever.retrieve
    h.lexical_retriever.retrieve = lambda q, **kw: seen.append(q) or real(q, **kw)
    for mode in ("off", "dense", "on"):
        monkeypatch.setenv("CONTRACTLENS_SCOPED_QUERY_NAMES", mode)
        h.retrieve("Does Spare Backup pay?", top_k=1, filter_doc_ids=["d1"])
    assert seen == ["Does Spare Backup pay?", "Does Spare Backup pay?", "Does pay?"]
    monkeypatch.delenv("CONTRACTLENS_SCOPED_QUERY_NAMES")


def test_scoped_idf_ranks_by_words_rare_inside_the_contract():
    """A party name rare in the library but on every page of its own contract must not
    outrank the clause words when the search is limited to that contract."""
    from tests.test_adaptive_retrieval import make_test_chunk
    own = [make_test_chunk(f"o{i}", "d1", f"Acme supports Acme customers, Acme item {i}.") for i in range(6)]
    own.append(make_test_chunk("t", "d1", "Acme may terminate on notice."))
    own.append(make_test_chunk("n", "d1", "Either party may terminate this agreement on thirty days notice."))
    others = [make_test_chunk(f"x{i}", f"d{i+2}", "Either party may terminate on notice.") for i in range(30)]
    q = "When can Acme terminate on notice?"
    scoped = BM25Retriever(own + others, scoped_idf=True).retrieve(q, top_k=3, filter_doc_ids=["d1"])
    assert [c.chunk_id for c, _ in scoped][:2] in (["t", "n"], ["n", "t"])
