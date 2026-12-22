r"""Reciprocal Rank Fusion (RRF) Hybrid Retrieval for ContractLens.

Combines rankings from BM25 (lexical) and Dense (semantic) retrievers using
the standard Reciprocal Rank Fusion formula:
    RRF_score(d) = \sum_{m \in Models} \frac{1}{k + rank_m(d)}

Preserves individual retrieval rankings, composite scores, and 100% chunk provenance.
"""

import os
import re
from typing import List, Dict, Any, Optional, Tuple

from src.models.chunk import RetrievalChunk
from src.retrieval.lexical import BM25Retriever
from src.retrieval.dense import BaseDenseRetriever


class HybridRRFRetriever:
    """Hybrid retriever combining Lexical (BM25) and Dense (Semantic) rankings via RRF."""

    def __init__(
        self,
        lexical_retriever: BM25Retriever,
        dense_retriever: BaseDenseRetriever,
        rrf_k: int = 60,
        dense_weight: Optional[float] = None,
    ):
        self.lexical_retriever = lexical_retriever
        self.dense_retriever = dense_retriever
        self.rrf_k = rrf_k
        # How much a dense rank counts next to a keyword rank (1.0 = classic RRF).
        self.dense_weight = 1.0 if dense_weight is None else float(dense_weight)

    def _drop_scope_names(self, query: str, filter_doc_ids: Optional[List[str]]) -> str:
        """When the search is already limited to some contracts, remove the words that
        only name those contracts ("Acme" in "How much notice does Acme need to give?" when
        searching "Acme - Example Services Agreement.pdf").
        Inside its own contract a party name is on every page, so it pulls up pages
        full of the name instead of the clause asked about. Only capitalised query
        words that appear in the scoped files' names are removed, and the query is
        left as it was if nothing would remain.
        CONTRACTLENS_SCOPED_QUERY_NAMES: off (default), on (both sides), dense (dense
        side only). Off by default: on CUAD and the 40-question benchmark it lost about
        3 points of recall@5 on average, although it fixes cases such as the one above."""
        if not filter_doc_ids:
            return query
        wanted = set(filter_doc_ids)
        chunks = getattr(self.lexical_retriever, "chunks", None) or []
        names = {c.provenance.filename for c in chunks if c.document_id in wanted and c.provenance.filename}
        name_words = {w.lower() for n in names for w in re.findall(r"[A-Za-z][A-Za-z0-9&'-]*", n.rsplit(".", 1)[0]) if len(w) > 1}
        if not name_words:
            return query
        kept = [w for w in query.split()
                if not (w[:1].isupper() and re.sub(r"(?:'s|’s)$", "", re.sub(r"[^A-Za-z0-9&'’-]", "", w)).lower() in name_words)]
        stripped = " ".join(kept)
        return stripped if re.search(r"[A-Za-z]{3}", stripped) else query

    def retrieve(
        self,
        query: str,
        top_k: int = 10,
        filter_doc_ids: Optional[List[str]] = None,
        candidate_pool: int = 50,
    ) -> List[Tuple[RetrievalChunk, float]]:
        """Perform hybrid retrieval via RRF.

        Args:
            query: Natural language question or phrase.
            top_k: Number of final fused chunks to return.
            filter_doc_ids: Optional document filters.
            candidate_pool: Number of candidate chunks to fetch from each retriever.

        Returns:
            List of (RetrievalChunk, rrf_score) tuples sorted descending.
        """
        # Step 1: Retrieve candidate pools from both retrievers
        # Optional (see _drop_scope_names): drop the scoped contract's own name from
        # the query. Keyword search already discounts it through scoped IDF.
        mode = os.environ.get("CONTRACTLENS_SCOPED_QUERY_NAMES", "off").strip().lower()
        stripped = self._drop_scope_names(query, filter_doc_ids) if mode in ("dense", "on", "both") else query
        lexical_results = self.lexical_retriever.retrieve(
            stripped if mode in ("on", "both") else query, top_k=candidate_pool, filter_doc_ids=filter_doc_ids
        )
        dense_results = self.dense_retriever.retrieve(
            stripped, top_k=candidate_pool, filter_doc_ids=filter_doc_ids
        )

        # Step 2: Calculate RRF scores
        # rrf_score = sum(1.0 / (k + rank))
        chunk_map: Dict[str, RetrievalChunk] = {}
        rrf_scores: Dict[str, float] = {}

        # Process Lexical rankings (1-indexed rank)
        for rank, (chunk, score) in enumerate(lexical_results, start=1):
            cid = chunk.chunk_id
            chunk_map[cid] = chunk
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (self.rrf_k + rank))

        # Process Dense rankings (1-indexed rank)
        for rank, (chunk, score) in enumerate(dense_results, start=1):
            cid = chunk.chunk_id
            chunk_map[cid] = chunk
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (self.dense_weight / (self.rrf_k + rank))

        # Step 3: Sort by RRF score descending; stable tie-break by chunk_id
        ranked_items = sorted(
            rrf_scores.items(),
            key=lambda item: (-item[1], item[0])
        )

        # Step 4: Assemble top_k output
        final_results: List[Tuple[RetrievalChunk, float]] = []
        for cid, score in ranked_items[:top_k]:
            final_results.append((chunk_map[cid], score))

        return final_results
