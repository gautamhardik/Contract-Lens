"""BM25 Lexical Retrieval for ContractLens.

Provides deterministic lexical retrieval scoring using Okapi BM25 algorithm
with full preservation of chunk provenance, configurable top-k, and metadata filtering.
"""

import math
import os
import re
from typing import List, Dict, Any, Optional, Tuple
from collections import Counter

from src.models.chunk import RetrievalChunk


_VOWEL = re.compile(r"[aeiouy]")
_NO_UNDOUBLE = set("lsz")


def _scoped_idf_enabled() -> bool:
    return os.environ.get("CONTRACTLENS_BM25_SCOPED_IDF", "on").strip().lower() not in ("off", "false", "0", "no")


def _stem_enabled() -> bool:
    return os.environ.get("CONTRACTLENS_BM25_STEM", "on").strip().lower() not in ("off", "false", "0", "no")


def stem(token: str) -> str:
    """Light English suffix stripping, so word forms match: governs / governed /
    governing -> govern; terminate / terminated / termination -> terminat;
    parties -> party. Deliberately small (no dictionary): only alphabetic words of
    5+ letters, and a stem keeps at least 3 letters including a vowel. Numbers,
    amounts and section numbers are left alone."""
    if len(token) < 5 or not token.isalpha():
        return token
    w = token
    if w.endswith(("ies", "ied")) and len(w) > 5:
        return w[:-3] + "y"  # parties -> party, indemnified -> indemnify
    for suffix in ("ications", "ication"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            return w[: -len(suffix)] + "y"  # indemnification -> indemnify
    if w.endswith("sses"):
        return w[:-2]
    for suffix in ("ations", "ation", "ions", "ion", "ings", "ing", "edly", "ed", "es", "s"):
        if not w.endswith(suffix):
            continue
        if suffix == "s" and w.endswith(("ss", "us", "is")):
            break
        if suffix == "es" and not w.endswith(("ches", "shes", "xes", "zes", "sses")):
            continue  # "notices" -> "notice" via "s"
        base = w[: -len(suffix)]
        if suffix in ("ations", "ation"):
            base += "at"  # "termination" -> "terminat", same as "terminate"
        if len(base) < 3 or not _VOWEL.search(base):
            break
        w = base
        if suffix in ("ing", "ings", "ed", "edly") and len(w) > 3 and w[-1] == w[-2] and w[-1] not in _NO_UNDOUBLE \
                and not _VOWEL.match(w[-1]):
            w = w[:-1]  # "transferred" -> "transfer"
        break
    if w.endswith("e") and len(w) > 4:
        w = w[:-1]  # "terminate" -> "terminat", "notice" -> "notic"
    return w


def tokenize(text: str, stem_words: Optional[bool] = None) -> List[str]:
    """Clean, lowercase, and tokenize text into words (stemmed unless
    CONTRACTLENS_BM25_STEM=off or stem_words=False)."""
    if not text:
        return []
    tokens = re.findall(r'\b[a-zA-Z0-9_\-\.\$]+\b', text.lower())
    if stem_words is None:
        stem_words = _stem_enabled()
    return [stem(t) for t in tokens] if stem_words else tokens


class BM25Retriever:
    """Deterministic BM25 Okapi retriever for RetrievalChunks."""

    def __init__(
        self,
        chunks: List[RetrievalChunk],
        k1: float = 1.5,
        b: float = 0.75,
        epsilon: float = 0.25,
        stem_words: Optional[bool] = None,
        scoped_idf: Optional[bool] = None,
    ):
        self.stem_words = _stem_enabled() if stem_words is None else stem_words
        # When a search is limited to some contracts, judge how rare a word is within
        # those contracts. Otherwise a party name ("Acme") counts as rare across
        # the library and outweighs the words that matter ("terminate", "notice"),
        # although inside its own contract it is on every page.
        self.scoped_idf = _scoped_idf_enabled() if scoped_idf is None else scoped_idf
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.epsilon = epsilon
        self.corpus_size = len(chunks)
        
        # Tokenize corpus and calculate statistics
        self.doc_tokens: List[List[str]] = []
        self.doc_lens: List[int] = []
        self.doc_freqs: Dict[str, int] = Counter()
        
        total_len = 0
        for chunk in self.chunks:
            tokens = tokenize(chunk.text, self.stem_words)
            self.doc_tokens.append(tokens)
            l = len(tokens)
            self.doc_lens.append(l)
            total_len += l
            
            # Count document frequencies
            unique_tokens = set(tokens)
            for token in unique_tokens:
                self.doc_freqs[token] += 1
                
        self.avgdl = (total_len / self.corpus_size) if self.corpus_size > 0 else 1.0
        
        # Precompute IDF
        self.idf: Dict[str, float] = {}
        negative_idfs = []
        for token, freq in self.doc_freqs.items():
            # Standard Lucene/BM25 IDF: log(1 + (N - n + 0.5) / (n + 0.5))
            idf_val = math.log(1.0 + (self.corpus_size - freq + 0.5) / (freq + 0.5))
            self.idf[token] = idf_val
            if idf_val < 0:
                negative_idfs.append(token)
                
        # Handle negative idf if any
        if negative_idfs:
            avg_idf = sum(v for v in self.idf.values() if v > 0) / (len(self.idf) - len(negative_idfs) or 1)
            eps_idf = self.epsilon * avg_idf
            for token in negative_idfs:
                self.idf[token] = eps_idf

    def retrieve(
        self,
        query: str,
        top_k: int = 10,
        filter_doc_ids: Optional[List[str]] = None,
    ) -> List[Tuple[RetrievalChunk, float]]:
        """Retrieve top_k chunks matching query using BM25 scoring.
        
        Returns:
            List of (RetrievalChunk, bm25_score) tuples sorted descending by score.
        """
        if not self.chunks or not query or not query.strip():
            return []

        query_tokens = tokenize(query, self.stem_words)
        if not query_tokens:
            return []

        scores: List[Tuple[int, float]] = []
        filter_set = set(filter_doc_ids) if filter_doc_ids else None

        idf = self.idf
        if filter_set and self.scoped_idf:
            scope = [i for i, c in enumerate(self.chunks) if c.document_id in filter_set]
            if scope:
                q_terms = set(query_tokens)
                df: Counter = Counter()
                for i in scope:
                    df.update(q_terms.intersection(self.doc_tokens[i]))
                n = len(scope)
                idf = {t: math.log(1.0 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in q_terms if df[t]}

        for idx, (chunk, tokens, doc_len) in enumerate(zip(self.chunks, self.doc_tokens, self.doc_lens)):
            if filter_set and chunk.document_id not in filter_set:
                continue

            term_counts = Counter(tokens)
            score = 0.0
            for q_term in query_tokens:
                if q_term in term_counts:
                    tf = term_counts[q_term]
                    term_idf = idf.get(q_term, 0.0)
                    denom = tf + self.k1 * (1.0 - self.b + self.b * (doc_len / self.avgdl))
                    score += term_idf * ((tf * (self.k1 + 1.0)) / denom)

            # Boost if section title or number appears in query
            if chunk.provenance.section_title:
                title_tokens = set(tokenize(chunk.provenance.section_title, self.stem_words))
                matching_title = sum(1 for qt in query_tokens if qt in title_tokens)
                if matching_title > 0:
                    score += 0.5 * matching_title

            if score > 0.0:
                scores.append((idx, score))

        # Sort descending by score; stable tie-break by chunk_id
        scores.sort(key=lambda item: (-item[1], self.chunks[item[0]].chunk_id))

        results: List[Tuple[RetrievalChunk, float]] = []
        for idx, score in scores[:top_k]:
            results.append((self.chunks[idx], score))

        return results
