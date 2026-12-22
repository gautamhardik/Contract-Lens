"""Top-Level ContractLens Agent Facade.

Provides:
- ContractAgent: The primary agent entry point orchestrating routing, planning, and execution.
"""

import re
from typing import Optional, Dict, Any, List

from src.models.canonical import CanonicalDocument
from src.models.intelligence import ContractIntelligence
from src.models.obligation import ContractObligation, LifecycleEvent
from src.retrieval.fusion import HybridRRFRetriever
from src.evidence.resolver import EvidenceResolver
from src.graph.query import ContractGraphQueryEngine
from src.rag.generator import GroundedAnswerGenerator, BaseLLMProvider
from src.agent.models import AgentResponse, AgentRouteCategory, AgentTrace
from src.rag.models import ClaimVerificationStatus
from src.agent.tools import (
    ToolRegistry,
    SearchContractEvidenceTool,
    QueryContractGraphTool,
    GetContractDetailsTool,
    GetContractObligationsTool,
    GetContractTimelineTool,
    GetContractAmendmentsTool,
    CompareDocumentsTool,
    BuildGroundedAnswerTool,
    AgentContext,
)
from src.agent.router import AgentRouter
from src.agent.planner import BaseAgentPlanner, DeterministicPlanner
from src.agent.executor import AgentExecutor
from src.agent.understanding import ContractQueryUnderstander


SINGLE_CONTRACT_ROUTES = {
    AgentRouteCategory.DIRECT_RETRIEVAL,
    AgentRouteCategory.CONTRACT_DETAILS,
    AgentRouteCategory.OBLIGATION_QUERY,
    AgentRouteCategory.TIMELINE_QUERY,
    AgentRouteCategory.AMENDMENT_QUERY,
}

_FACT_PATTERNS = (
    r"governing law|\blaws?\b|\bgovern(?:s|ed)\b|laws? of (?:the )?state|which state|jurisdiction|choice of law",
    r"effective date|dated as of|commence|start date|take[sn]? effect|\bdate of (?:this|the) (?:agreement|contract)",
    r"expir|initial term|terminat\w* date|end date|renew",
    r"\bparties\b|\bparty\b|who (?:is|are) the|entities|counterpart",
    r"payment terms?|\bnet\s*\d+|invoice|payable",
    r"notice period|days'? notice|terminat\w* notice|cure period",
)

# A question that puts a party in a role ("X's obligations as the supplier", "does X have
# customer obligations") may have the role wrong. The contract's opening clause defines
# who is who, so it is added to the evidence and the model checks the premise against it.
_ROLE_WORDS = (r"supplier|vendor|seller|manufacturer|service provider|provider|contractor|licensor|lender|"
               r"customer|buyer|purchaser|client|licensee|borrower|reseller|distributor|agent")
ROLE_ASSERTION = rf"\bas (?:the |a |an )?(?:{_ROLE_WORDS})\b|\b(?:{_ROLE_WORDS})(?:'s)? (?:obligations|duties|responsibilities)\b|\bdesignated as\b"


def scope_for_query(query, understanding, catalog, route):
    """Document ids a single-contract question should be restricted to."""
    from src.catalog.doc_resolver import resolve_document, resolve_documents
    import re as _re
    target = getattr(understanding, "target_document_id", None) or resolve_document(query, catalog)
    if not target:
        return None
    scope = [target]
    links = dict(getattr(catalog, "parent_child_candidates", {}) or {})  # amendment_id -> parent_id
    # An amendment changes its parent agreement, so what the agreement says now can sit
    # in either document. A question about an amended agreement therefore always searches
    # its amendments too (it used to do so only when the word "amendment" appeared, and
    # answered from the superseded original otherwise).
    for a_id, p_id in links.items():
        if p_id == target and a_id not in scope:
            scope.append(a_id)
    # Amendment questions about how the original changed need the parent as well.
    if route == AgentRouteCategory.AMENDMENT_QUERY or _re.search(r"\bamend", query.lower()):
        parent = links.get(target)
        if parent and parent not in scope:
            scope.append(parent)
    return scope


def add_fact_lookup(query, plan_calls, route_params):
    """Prepend a structured-fact lookup for metadata questions about one contract."""
    import re as _re
    from src.agent.models import ToolCall
    scope = route_params.get("filter_doc_ids") or []
    if route_params.get("scope_is_candidate_set"):
        scope = []  # several possible contracts: there is no single one to look facts up in
    doc_id = route_params.get("document_id") or (scope[0] if len(scope) >= 1 else None)
    from src.rag.formats import wants_contract_facts
    if not doc_id or not (any(_re.search(p, query.lower()) for p in _FACT_PATTERNS + (ROLE_ASSERTION,))
                          or wants_contract_facts(query)):
        return plan_calls
    if any(c.tool_name == "get_contract_details" for c in plan_calls):
        return plan_calls
    return [ToolCall(tool_name="get_contract_details", arguments={"document_id": doc_id}, call_id="call_fact_lookup")] + list(plan_calls)


_GROUP_OF_CONTRACTS = re.compile(
    r"\b(?P<which>both|all|these|those|the|my)\s+(?:of\s+)?(?:(?:the|my|these|two|three|loaded|selected)\s+)*"
    r"(?:contracts|agreements|doc(?:ument)?s|files|pdfs)\b|\b(?:each|every)\s+(?:contract|agreement|doc(?:ument)?|file|pdf)\b", re.I)


def contracts_meant_together(query, document_ids, catalog):
    """"Summary of both docs", "liability in all contracts": the two or three contracts
    selected (or loaded, when none is selected) that must each be read. One search over
    all of them returned passages of only one. [] when that is not what is asked."""
    from src.catalog.doc_resolver import named_documents
    m = _GROUP_OF_CONTRACTS.search(query or "")
    if not m or catalog is None:
        return []
    ids = list(document_ids or getattr(catalog, "documents", None) or [])
    both = (m.group("which") or "").lower() == "both"
    if not 2 <= len(ids) <= (2 if both else 3) or named_documents(query, catalog):
        return []
    return ids


def plan_comparison(query, document_ids, catalog):
    """Two or three contracts (selected, or named in the question): read the matching
    clauses of each, so the answer compares what they say. More, or none named: a table
    of the extracted fields, one row per contract."""
    from src.agent.models import ToolCall
    from src.catalog.doc_resolver import named_documents
    # "industry standard" is not a contract, though "Industry" may be in a party's name.
    text = re.sub(r"(?i)\bindustry(?:[\s-]+(?:standards?|practice|norms?|average))?\b|\bmarket\s+(?:standards?|practice|terms?)\b", " ", query)
    ids = list(document_ids or [])
    if len(ids) < 2:
        ids += [d for d in named_documents(text, catalog) if d not in ids]
    others = re.search(r"(?i)\b(?:all|every|each|other|rest|across)\b[^?.]*\b(?:contracts?|agreements?|ones|documents?)\b|\bthe\s+(?:others|rest)\b", query)
    if len(ids) == 1 and not others:
        return [ToolCall(tool_name="search_contract_evidence", call_id="call_search_1",
                         arguments={"query": query, "top_k": 8, "filter_doc_ids": ids})]
    if 2 <= len(ids) <= 3:
        calls = []
        for i, did in enumerate(ids, 1):
            calls.append(ToolCall(tool_name="get_contract_details", arguments={"document_id": did}, call_id=f"call_cmp_details_{i}"))
            calls.append(ToolCall(tool_name="search_contract_evidence", call_id=f"call_cmp_search_{i}",
                                  arguments={"query": query, "top_k": 10 // len(ids), "filter_doc_ids": [did]}))
        return calls
    return [ToolCall(tool_name="compare_documents", call_id="call_compare_1",
                     arguments={"document_ids": ids if len(ids) > 3 else [], "question": query})]


class ContractAgent:
    """The controlled ContractLens operational intelligence agent."""

    def __init__(
        self,
        retriever: HybridRRFRetriever,
        resolver: EvidenceResolver,
        query_engine: ContractGraphQueryEngine,
        intel_map: Dict[str, ContractIntelligence],
        obligations: List[ContractObligation],
        events: List[LifecycleEvent],
        llm_provider: BaseLLMProvider,
        planner: Optional[BaseAgentPlanner] = None,
    ):
        self.retriever = retriever
        self.resolver = resolver
        self.query_engine = query_engine
        self.intel_map = intel_map
        self.obligations = obligations
        self.events = events
        self.llm_provider = llm_provider
        self.planner = planner or DeterministicPlanner()

        # Build context
        self.context = AgentContext(
            documents=resolver.doc_map,
            intelligences=intel_map,
            obligations=obligations,
            events=events,
        )

        # Build and populate ToolRegistry
        self.registry = ToolRegistry()
        self._register_default_tools()

        # Build executor
        self.executor = AgentExecutor(self.registry)

    def _register_default_tools(self) -> None:
        """Register the 8 core typed contract tools."""
        self.registry.register(SearchContractEvidenceTool(self.retriever, self.resolver))
        self.registry.register(QueryContractGraphTool(self.query_engine))
        self.registry.register(GetContractDetailsTool(self.intel_map))
        self.registry.register(GetContractObligationsTool(self.obligations))
        self.registry.register(GetContractTimelineTool(self.events))
        self.registry.register(GetContractAmendmentsTool(self.intel_map))
        self.registry.register(CompareDocumentsTool(self.intel_map, self.obligations))
        self.registry.register(BuildGroundedAnswerTool(GroundedAnswerGenerator(self.llm_provider)))

    def process_query(
        self,
        query: str,
        catalog: Optional[Any] = None,
        document_id: Optional[str] = None,
        document_ids: Optional[List[str]] = None,
        step_callback: Optional[Any] = None
    ) -> AgentResponse:
        # If catalog not provided explicitly, derive it from agent runtime context
        if catalog is None and hasattr(self, "context") and self.context.documents:
            try:
                from src.catalog.catalog import ContractCatalog
                catalog = ContractCatalog.from_runtime(
                    documents=self.context.documents,
                    intelligences=self.intel_map or self.context.intelligences
                )
            except Exception:
                catalog = None

        from src.agent.smalltalk import reply
        chat = reply(query, catalog)
        if chat is not None:
            return AgentResponse(
                query=query, answer=chat, grounding_status=ClaimVerificationStatus.GENERAL_KNOWLEDGE, citations=[],
                trace=AgentTrace(query=query, route=AgentRouteCategory.UNANSWERABLE, steps=[], total_latency_ms=0.0, total_tool_calls=0),
                metadata={"answer_mode": "assistant", "verified": False, "answers_question_checked": False})
        if catalog is not None:
            from src.catalog.doc_resolver import correct_names
            query = correct_names(query, catalog)

        # 1. Deterministic Query Understanding
        target_doc = document_id or (document_ids[0] if document_ids and len(document_ids) == 1 else None)
        understanding = ContractQueryUnderstander.analyze_query(
            query=query,
            catalog=catalog,
            target_document_id=target_doc
        )

        # 2. Deterministic Rule-First Routing
        route, route_params = AgentRouter.route_query(
            query=query,
            catalog=catalog,
            understanding=understanding
        )

        # If user explicitly scoped document_id(s), ensure route_params respects it
        if target_doc and "document_id" in route_params and not route_params["document_id"]:
            route_params["document_id"] = target_doc

        if document_ids:
            route_params["filter_doc_ids"] = document_ids
        elif document_id:
            route_params["filter_doc_ids"] = [document_id]
        elif catalog is not None and route in SINGLE_CONTRACT_ROUTES:
            # Scope retrieval to the contract(s) the question names. Without this,
            # clause search ran over the whole corpus and returned look-alike
            # contracts (e.g. an MSA's amendment for questions about the MSA).
            scope = scope_for_query(query, understanding, catalog, route)
            if scope:
                route_params["filter_doc_ids"] = scope
                if "document_id" in route_params and not route_params.get("document_id"):
                    route_params["document_id"] = scope[0]
            else:
                # No single contract is clear. If the names in the question still point
                # to a small set (an amendment and its parent, or contracts sharing a
                # party), search only those instead of the whole corpus.
                from src.catalog.doc_resolver import plausible_documents
                candidates = plausible_documents(query, catalog)
                if candidates:
                    route_params["filter_doc_ids"] = candidates
                    route_params["scope_is_candidate_set"] = True

        # 3. Plan Tool Invocations
        plan_calls = self.planner.plan(query, route, route_params)
        plan_calls = add_fact_lookup(query, plan_calls, route_params)
        comparing = False
        selected = document_ids or ([document_id] if document_id else None)
        together = (contracts_meant_together(query, selected, catalog)
                    if route in (AgentRouteCategory.DIRECT_RETRIEVAL, AgentRouteCategory.COMPARISON_QUERY) else [])
        if route == AgentRouteCategory.COMPARISON_QUERY or together:
            selected = together or selected
            plan_calls = plan_comparison(query, selected, catalog)
            comparing = True
            if len(plan_calls) == 1 and plan_calls[0].tool_name == "search_contract_evidence":
                # Only one contract is involved: an ordinary question about it.
                only = plan_calls[0].arguments["filter_doc_ids"]
                route_params["filter_doc_ids"], route_params["document_id"] = only, only[0]
                plan_calls, comparing = add_fact_lookup(query, plan_calls, route_params), False
        # Structured tools (obligations, timeline, amendments) only cover what the
        # extractors recognised; always add a clause search scoped to the same
        # contract(s) so the answer can cite the actual text.
        if (route in SINGLE_CONTRACT_ROUTES and route_params.get("filter_doc_ids")
                and not any(c.tool_name == "search_contract_evidence" for c in plan_calls)):
            from src.agent.models import ToolCall as _TC
            plan_calls = list(plan_calls) + [_TC(
                tool_name="search_contract_evidence",
                arguments={"query": query, "top_k": 6, "filter_doc_ids": route_params["filter_doc_ids"]},
                call_id="call_scoped_search",
            )]
        # Which contracts to search is decided by the resolver (or the user's explicit
        # selection), never by the planner: an LLM-chosen filter is a guess, and a wrong
        # one hides the clause that answers the question.
        for call in plan_calls:
            if call.tool_name == "search_contract_evidence" and not comparing:
                resolved = route_params.get("filter_doc_ids") or (
                    [route_params["document_id"]] if route_params.get("document_id") else None)
                call.arguments["filter_doc_ids"] = resolved
                # One contract: read a little deeper into it. On unseen CUAD contracts the
                # clause that answered a declined question often ranked 7th-8th (2026-12-22).
                if resolved and len(resolved) == 1:
                    from src.env import env_int as _env_int
                    call.arguments["top_k"] = max(int(call.arguments.get("top_k") or 0),
                                                  _env_int("CONTRACTLENS_SCOPED_TOP_K", 8))

        # This turn's catalog goes into a per-request copy of the context: the agent is
        # shared by concurrent requests, and writing it onto self.context let one
        # request's catalog leak into another's tools.
        turn_context = self.context
        if catalog is not None:
            if hasattr(self.context, "model_copy"):
                turn_context = self.context.model_copy(update={"catalog": catalog})
            else:
                import copy
                turn_context = copy.copy(self.context)
                turn_context.catalog = catalog

        # 4. Controlled Execution with Guardrails & Verification
        response = self.executor.execute_plan(
            query=query,
            route=route,
            plan_calls=plan_calls,
            context=turn_context,
            step_callback=step_callback,
        )

        # Attach understanding summary to response metadata for traceability
        response.metadata["understanding"] = {
            "intent": understanding.intent.value,
            "target_document_id": understanding.target_document_id,
            "roles": [r.model_dump() for r in understanding.role_candidates],
            "entities": [e.model_dump() for e in understanding.entity_references],
            "temporal_cues": [t.model_dump() for t in understanding.temporal_cues],
            "comparison": understanding.comparison_cue.model_dump() if understanding.comparison_cue else None,
            "expanded_query": understanding.expanded_query.expanded_query,
        }

        return response
