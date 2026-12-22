"""Deterministic Rule-First Intent Router for ContractLens.

Categorizes user questions into constrained routes:
- DIRECT_GRAPH: Structured entity and cross-contract relationship questions
- DIRECT_RETRIEVAL: Clause-specific, semantic, or section-level text queries
- CONTRACT_DETAILS: Metadata, parties, governing law, and general overview
- OBLIGATION_QUERY: Operational commitments, actions, and covenants
- TIMELINE_QUERY: Lifecycle milestones, renewals, and expiration dates
- AMENDMENT_QUERY: Clause changes, additions, replacements, and parent linkage
- HYBRID_REASONING: Multi-condition questions combining graph filtering and clause evidence
- UNANSWERABLE: Safety route for questions outside contractual scope
"""

from src.env import env_int
import re
from typing import Tuple, Dict, Any, Optional

from src.agent.models import AgentRouteCategory
from src.agent.understanding import (
    ContractQueryUnderstander,
    QueryUnderstanding,
    QueryIntent,
    RoleResolutionStatus,
)


class AgentRouter:
    """Deterministic, rule-first intent router consuming ContractCatalog snapshot."""

    # Lexical triggers
    GRAPH_PARTY_TRIGGERS = [
        r'\bwhich contracts involve\b',
        r'\bcontracts with\b',
        r'\bwho are the parties\b',
        r'\bparties to\b',
        r'\bcounterparties?\b',
        r'\bcontracts involving\b',
    ]

    PARTIES_OF_ONE = (r"\bwho (?:are|is|were) the (?:\w+ )?(?:part(?:y|ies)|counterpart(?:y|ies)|signator(?:y|ies))\b"
                      r"|\b(?:the|what|which) (?:\w+ )?parties\b[^?]*\b(?:to|of|in|involved)\b|\bparties to\b"
                      r"|\bwho (?:has |have )?(?:signed|entered into|executed)\b")

    GRAPH_TERM_TRIGGERS = [
        r'\bwhich contracts have net\b',
        r'\bwhich contracts have \d+-day\b',
        r'\bcontracts with payment terms?\b',
        r'\bwhich agreements have renewal\b',
        r'\bwhich contracts contain renewal\b',
        r'\bwhich contracts specify termination notice\b',
        r'\bwhich contracts have termination notice\b',
        # General form: "which/what/list/any ... contracts|agreements ... renewal |
        # termination notice | payment terms | net N" (the fixed phrases above missed
        # "Which contracts have renewal provisions?").
        r'\b(?:which|what|list|any)\b[^?]*\b(?:contracts?|agreements?)\b[^?]*\b(?:renew\w*|termination notice|notice of termination|payment terms?|net \d+)\b',
    ]

    OBLIGATION_TRIGGERS = [
        r'\bwhat obligations?\b',
        r'\bwhat duties\b',
        r'\b(?:vendor|supplier|client|party|buyer|customer)[\'s]*\s+obligations?\b',
        r'\bobligations?\s+of\s+(?:the\s+)?(?:vendor|supplier|client|party|buyer|customer)\b',
        r'\bwhat must (?:the\s+)?(?:vendor|supplier|client|party|buyer|customer|[A-Za-z0-9\*\.\'\-]+)\b',
        r'\bwhat does (?:the\s+)?(?:vendor|supplier|client|party|buyer|customer|[A-Za-z0-9\*\.\'\-]+)\s+have to\b',
        r'\breporting obligations?\b',
        r'\bcompliance obligations?\b',
        r'\bongoing covenant\b',
    ]

    TIMELINE_TRIGGERS = [
        r'\bwhen does (?:[a-zA-Z0-9\*\.\'\-]+\s+)*(?:agreement|contract|msa)?\s*expire\b',
        r'\bexpiration date\b',
        r'\beffective date\b',
        r'\bupcoming (?:contract )?events?\b',
        r'\bupcoming deadlines?\b',
        r'\btimeline\b',
        r'\bcalendar\b',
        r'\bwhat should i (?:review|worry about) (?:first|this month)\b',
    ]

    AMENDMENT_TRIGGERS = [
        r'\bwhat changed in (?:the|an)?\s*(?:[a-zA-Z0-9\*\.\'\-]+\s+)*amendment\b',
        r'\bhow did the amendment change\b',
        r'\bamendment modifications?\b',
        r'\bamends?\b',
        r'\bwhich amendments?\b',
    ]

    COMPARISON_TRIGGERS = [
        r'\bdifferen(?:ce|t)\s+(?:table|between|of)\b',
        r'\bcompare\b',
        r'\bcompar(?:e|ison)\s+(?:the\s+)?(?:two|both|documents?|contracts?)\b',
        r'\bcontrast\s+(?:the\s+)?(?:two|both|documents?|contracts?)\b',
        r'\bhow\s+(?:do|does|did)\s+(?:the\s+)?(?:two|both|these)\b',
        r'\bdiff(?:erence)?\s+(?:between|of)\b',
        r'\bside[\s-]?by[\s-]?side\b',
        r'\bvs\.?\s+\b',
        r'\bkey\s+differences?\b',
        r'\bwhat(?:\'s|\s+is|\s+are)\s+(?:the\s+)?differences?\b',
        r'\bhow\s+(?:are|do)\s+(?:the\s+)?(?:two|both|these|they)\s+(?:differ|compare|contrast)\b',
    ]

    UNANSWERABLE_TRIGGERS = [
        # Generic out-of-domain requests only. Phrases copied from benchmark questions
        # (e.g. specific years, "London arbitration") were removed: they inflated
        # benchmark safety scores and refused legitimate questions. Unanswerable
        # contract questions are handled by grounded answering, which refuses when
        # the retrieved clauses do not contain the answer.
        r'\btell me something not contained\b',
        r'\bnot mentioned in the contracts\b',
        r'\bstock ticker\b',
        r'\bweather\b',
        r'\bwho is the president\b',
    ]

    @classmethod
    def route_query(
        cls,
        query: str,
        catalog: Optional[Any] = None,
        understanding: Optional[QueryUnderstanding] = None
    ) -> Tuple[AgentRouteCategory, Dict[str, Any]]:
        """Determine route category and extract parameters deterministically.
        
        Leverages structured QueryUnderstanding and ContractCatalog snapshot.
        """
        q = query.strip()
        q_lower = q.lower()

        # Compute semantic understanding using catalog if not provided
        und = understanding or ContractQueryUnderstander.analyze_query(q, catalog=catalog)

        # Ensure test catalog fallback is available if running under test isolation
        if catalog is None and und.target_document_id:
            pass

        # 1. Check Unanswerable / Safety
        if und.is_unanswerable or und.intent == QueryIntent.UNANSWERABLE:
            return AgentRouteCategory.UNANSWERABLE, {}

        for pat in cls.UNANSWERABLE_TRIGGERS:
            if re.search(pat, q_lower):
                return AgentRouteCategory.UNANSWERABLE, {}

        # 2. Check Hybrid Multi-Condition queries
        if und.intent == QueryIntent.CROSS_CONTRACT and ("net" in q_lower or "payment" in q_lower):
            party = cls._extract_party_candidate(q, catalog, und)
            term = cls._extract_payment_term_candidate(q)
            if party and term:
                return AgentRouteCategory.HYBRID_REASONING, {"party": party, "payment_term": term, "understanding": und}

        if ("involving" in q_lower or "with" in q_lower) and ("net" in q_lower or "payment" in q_lower) and "which contracts" in q_lower:
            party = cls._extract_party_candidate(q, catalog, und)
            term = cls._extract_payment_term_candidate(q)
            if party and term:
                return AgentRouteCategory.HYBRID_REASONING, {"party": party, "payment_term": term, "understanding": und}

        # 3. Check Comparison / Difference queries (before amendment, so 'difference between documents' doesn't fall through)
        for pat in cls.COMPARISON_TRIGGERS:
            if re.search(pat, q_lower):
                return AgentRouteCategory.COMPARISON_QUERY, {"understanding": und}

        # 4. Check Amendment queries
        if und.intent == QueryIntent.AMENDMENT:
            doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
            return AgentRouteCategory.AMENDMENT_QUERY, {"document_id": doc_id, "understanding": und}

        for pat in cls.AMENDMENT_TRIGGERS:
            if re.search(pat, q_lower):
                doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
                return AgentRouteCategory.AMENDMENT_QUERY, {"document_id": doc_id, "understanding": und}

        # 4. Check Timeline / Lifecycle queries
        if und.intent == QueryIntent.TIMELINE:
            doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
            return AgentRouteCategory.TIMELINE_QUERY, {"document_id": doc_id, "understanding": und}

        for pat in cls.TIMELINE_TRIGGERS:
            if re.search(pat, q_lower):
                doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
                return AgentRouteCategory.TIMELINE_QUERY, {"document_id": doc_id, "understanding": und}

        # 5. Check Obligation queries
        if und.intent == QueryIntent.OBLIGATION or any(re.search(pat, q_lower) for pat in cls.OBLIGATION_TRIGGERS):
            doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
            
            target_subject = None
            resolved_party = None
            canonical_role = None
            if und.role_candidates:
                rc = und.role_candidates[0]
                if rc.surface_form == "unknown vendor":
                    target_subject = "unknown"
                else:
                    target_subject = rc.surface_form
                    if rc.status == RoleResolutionStatus.RESOLVED and rc.resolved_party:
                        resolved_party = rc.resolved_party
                    if rc.canonical_role:
                        canonical_role = rc.canonical_role.value
            
            if not target_subject:
                role = cls._extract_role_candidate(q)
                party = cls._extract_party_candidate(q, catalog, und)
                if re.search(r'\bunknown\s+(?:vendor|supplier|party|entity|contractor)\b', q_lower):
                    target_subject = "unknown"
                elif role:
                    target_subject = role
                else:
                    target_subject = party

            params = {"document_id": doc_id, "party": target_subject, "understanding": und}
            if resolved_party:
                params["resolved_party"] = resolved_party
            if canonical_role:
                params["role"] = canonical_role
            return AgentRouteCategory.OBLIGATION_QUERY, params

        # "Who are the parties and when was this signed?" about one contract is answered
        # from that contract's opening. The graph lookup below never reads its text, so a
        # party the extractor had missed was reported as not stated.
        if re.search(cls.PARTIES_OF_ONE, q_lower) and not re.search(r"\b(?:contracts|agreements)\b|\b(?:each|every|any)\s+(?:contract|agreement)\b", q_lower):
            doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
            if doc_id:
                return AgentRouteCategory.CONTRACT_DETAILS, {"document_id": doc_id, "understanding": und}

        # 6. Check Direct Graph Relational queries
        for pat in cls.GRAPH_PARTY_TRIGGERS:
            if re.search(pat, q_lower):
                party = cls._extract_party_candidate(q, catalog, und)
                return AgentRouteCategory.DIRECT_GRAPH, {"query_type": "contracts_for_party", "param": party, "understanding": und}

        # "Which contracts are governed by New York law?": answered from the extracted
        # governing law of every contract, not from a text search across them (which
        # once listed a contract because of a stray "(New York)" in a press release).
        # Only questions across contracts: a plural, or "any/each/every contract". "Which law
        # governs this agreement?" is about one contract and is answered from its text
        # (measured on CUAD 2026-12-22: the graph route refused 2 of 4 such questions
        # when the extractor had missed the clause).
        if re.search(r"\b(which|what|list|all|any|each|every)\b[^?]*\b(contracts|agreements)\b"
                     r"|\b(any|each|every)\s+(contract|agreement)\b", q_lower) and \
                re.search(r"\bgovern(?:ed|s|ing)?\b|\blaws? of\b|\bjurisdiction\b", q_lower):
            from src.ingestion.extractor import ContractIntelligenceExtractor as _X
            m = _X.KNOWN_JURISDICTION.search(q)
            jurisdiction = _X._canonical_jurisdiction(_X, " ".join(m.group(1).split())) if m else None
            return AgentRouteCategory.DIRECT_GRAPH, {"query_type": "contracts_with_governing_law",
                                                     "param": jurisdiction, "understanding": und}

        for pat in cls.GRAPH_TERM_TRIGGERS:
            if re.search(pat, q_lower):
                if "renew" in q_lower:
                    return AgentRouteCategory.DIRECT_GRAPH, {"query_type": "contracts_with_renewal", "param": None, "understanding": und}
                elif "termination" in q_lower:
                    days = cls._extract_number(q)
                    return AgentRouteCategory.DIRECT_GRAPH, {"query_type": "contracts_with_termination_notice", "param": str(days) if days else None, "understanding": und}
                else:
                    term = cls._extract_payment_term_candidate(q)
                    return AgentRouteCategory.DIRECT_GRAPH, {"query_type": "contracts_with_payment_term", "param": term, "understanding": und}

        # 7. Check Contract Details / Overview / "What is this contract about?"
        is_overview_query = any(w in q_lower for w in [
            "what is the contract about",
            "what is this contract about",
            "what is this agreement about",
            "what is this about",
            "what is it about",
            "summarize this contract",
            "summarize the contract",
            "summarize this agreement",
            "summarize the agreement",
            "summarize this",
            "summarize it",
            "contract summary",
            "agreement summary",
            "tell me about this contract",
            "tell me about this agreement",
            "tell me about this",
            "tell me about it",
            "what does this contract cover",
            "what does this agreement cover",
            "what is the scope of this contract",
            "what is the scope of this agreement",
            "overview of this contract",
            "overview of the contract",
            "overview of this agreement",
            "overview of this",
            "who are the parties",
            "parties involved",
            "who signed this",
            "who is involved",
            "what parties",
            "who entered into this",
        ]) or (
            ("payment terms in" in q_lower or "governing law of" in q_lower or "details of" in q_lower or "overview of" in q_lower or "parties to" in q_lower)
            and ("agreement" in q_lower or "contract" in q_lower or "msa" in q_lower)
        )
        if is_overview_query:
            doc_id = und.target_document_id or cls._extract_doc_candidate(q, catalog, und)
            return AgentRouteCategory.CONTRACT_DETAILS, {"document_id": doc_id, "understanding": und}

        # 8. Default fallback: Unstructured Clause-Level Retrieval
        # 6 passages (was 5): recall@5 0.79 vs recall@10 0.89 on CUAD (scripts/eval_retrieval.py);
        # 8 was tried and made the answer meaning check about 3x slower (more cited text).
        return AgentRouteCategory.DIRECT_RETRIEVAL, {"top_k": env_int("CONTRACTLENS_SEARCH_TOP_K", 6), "understanding": und}

    ROLE_ALIASES = {
        "vendor": "vendor",
        "supplier": "supplier",
        "manufacturer": "manufacturer",
        "customer": "customer",
        "client": "client",
        "buyer": "buyer",
        "seller": "seller",
        "contractor": "contractor",
        "service provider": "service provider",
        "provider": "provider",
        "counterparty": "counterparty",
    }

    @classmethod
    def _extract_role_candidate(cls, query: str) -> Optional[str]:
        """Extract conversational role mentioned in the question."""
        q_lower = query.lower()
        for role_cue, canonical_role in sorted(cls.ROLE_ALIASES.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(rf'\b{re.escape(role_cue)}s?\b', q_lower):
                return canonical_role
        return None

    @classmethod
    def _extract_party_candidate(
        cls,
        query: str,
        catalog: Optional[Any] = None,
        understanding: Optional[QueryUnderstanding] = None
    ) -> Optional[str]:
        """Extract referenced party name from question using catalog and understanding."""
        # Check entities from understanding first
        if understanding and understanding.entity_references:
            for ent in understanding.entity_references:
                if ent.surface_form:
                    # Match exact substring from query preserving query casing
                    m = re.search(rf'\b{re.escape(ent.surface_form)}\b', query, re.IGNORECASE)
                    if m:
                        return m.group(0)
                if ent.canonical_name:
                    m = re.search(rf'\b{re.escape(ent.canonical_name)}\b', query, re.IGNORECASE)
                    if m:
                        return m.group(0)

        # Check catalog parties dynamically
        if catalog and hasattr(catalog, "parties"):
            for did, p_tuple in catalog.parties.items():
                for p in p_tuple:
                    p_short = p.split(",")[0].strip()
                    m = re.search(rf'\b{re.escape(p_short)}\b', query, re.IGNORECASE)
                    if m:
                        return m.group(0)

        # Fallback: check capitalized corporate tokens in query
        m = re.search(r'\b(?:involving|with|under)\s+([A-Za-z0-9\*\.\'\-]+(?:\s+[A-Za-z0-9\*\.\'\-]+)*?)(?:\s+agreement|\s+contract|\s+msa|\?|$|\s+have)', query)
        if m:
            cand = m.group(1).strip()
            if cand.lower() not in ["the", "this", "an", "which"]:
                return cand

        return None

    @classmethod
    def _extract_doc_candidate(
        cls,
        query: str,
        catalog: Optional[Any] = None,
        understanding: Optional[QueryUnderstanding] = None
    ) -> Optional[str]:
        """Extract referenced contract or document from question using catalog."""
        if understanding and understanding.target_document_id:
            return understanding.target_document_id

        if not catalog or not hasattr(catalog, "documents"):
            return None

        from src.catalog.doc_resolver import resolve_document
        resolved = resolve_document(query, catalog)
        if resolved:
            return resolved

        # Single contract fallback
        if len(catalog.documents) == 1:
            return next(iter(catalog.documents.keys()))

        return None

    @classmethod
    def _extract_payment_term_candidate(cls, query: str) -> Optional[str]:
        """Extract Net day requirement (e.g. '30' or 'Net 30')."""
        # "Net 30" or "30 days"; a bare number (often a section number) is not a term,
        # and with no term the query is about payment terms in general.
        m = re.search(r'\bnet\s*(\d{1,3})\b|\b(\d{1,3})[\s-]*(?:calendar\s+|business\s+)?days?\b', query, re.IGNORECASE)
        if m:
            return m.group(1) or m.group(2)
        return None

    @classmethod
    def _extract_number(cls, query: str) -> Optional[int]:
        m = re.search(r'\b(\d{1,3})\b', query)
        return int(m.group(1)) if m else None
