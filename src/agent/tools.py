"""Deterministic Agent Tool Layer for ContractLens.

Implements the typed AgentTool protocol, core tools, and ToolRegistry:
1. search_contract_evidence: Hybrid RRF + EvidenceResolver -> Verified EvidenceBundle
2. query_contract_graph: ContractGraphQueryEngine -> Structured items + EvidenceReferences
3. get_contract_details: ContractIntelligence -> Verified contract metadata
4. get_contract_obligations: ContractObligation -> Filtered commitments (preserving UNKNOWN status)
5. get_contract_timeline: LifecycleEvent -> Milestone dates & unresolved constraints
6. get_contract_amendments: AmendmentFact -> Modification summaries & parent linkage
7. build_grounded_answer: Grounded RAG + ClaimVerifier -> VerifiedAnswer + Citations
"""

import re
import time
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Type, Set
from pydantic import BaseModel, Field, ValidationError, ConfigDict

from src.models.canonical import EvidenceReference, CanonicalDocument
from src.evidence.models import EvidenceBundle, EvidenceCitation
from src.evidence.resolver import EvidenceResolver
from src.retrieval.fusion import HybridRRFRetriever
from src.graph.query import ContractGraphQueryEngine, QueryResultItem
from src.models.intelligence import ContractIntelligence
from src.models.obligation import ContractObligation, LifecycleEvent, ObligationStatus
from src.rag.generator import GroundedAnswerGenerator, BaseLLMProvider
from src.rag.verifier import ClaimVerifier
from src.rag.models import GroundedAnswer, ClaimVerificationStatus, VerificationReport
from src.agent.models import ToolCall, ToolResult, ToolStatus


import logging
logger = logging.getLogger("contractlens.tools")

class AgentContext(BaseModel):
    """Execution context containing loaded repositories and engines."""
    documents: Dict[str, CanonicalDocument] = Field(default_factory=dict)
    intelligences: Dict[str, ContractIntelligence] = Field(default_factory=dict)
    obligations: List[ContractObligation] = Field(default_factory=list)
    events: List[LifecycleEvent] = Field(default_factory=list)
    catalog: Optional[Any] = None
    model_config = ConfigDict(arbitrary_types_allowed=True)


# ==============================================================================
# 1. TOOL SCHEMAS
# ==============================================================================

class SearchEvidenceArgs(BaseModel):
    query: str
    top_k: int = 5
    filter_doc_ids: Optional[List[str]] = None


# The query types QueryContractGraphTool handles (also what the LLM planner may propose).
GRAPH_QUERY_TYPES = (
    "contracts_for_party", "parties_for_contract", "contracts_with_payment_term",
    "contracts_with_renewal", "contracts_with_termination_notice", "contracts_with_governing_law", "amendments_for_contract",
    "obligations_for_party", "get_contract",
)


class QueryGraphArgs(BaseModel):
    query_type: str  # one of GRAPH_QUERY_TYPES
    param: Optional[str] = None


class GetContractDetailsArgs(BaseModel):
    document_id: str


class GetObligationsArgs(BaseModel):
    document_id: Optional[str] = None
    party_name: Optional[str] = None
    action_keyword: Optional[str] = None


class GetTimelineArgs(BaseModel):
    document_id: Optional[str] = None
    event_type: Optional[str] = None


class GetAmendmentsArgs(BaseModel):
    parent_document_id: Optional[str] = None
    amendment_document_id: Optional[str] = None


class CompareDocumentsArgs(BaseModel):
    document_ids: List[str] = Field(default_factory=list)  # empty: every loaded contract
    question: str = ""  # decides which columns are shown


class BuildGroundedAnswerArgs(BaseModel):
    query: str
    evidence_bundle: Optional[EvidenceBundle] = None
    graph_results: Optional[List[QueryResultItem]] = None


def _same_document(ref: str, document_id: str, filename: str) -> bool:
    """A document reference is its id or its full filename (case-insensitive, ".pdf"
    optional). Substrings no longer count: "1" or "a" matched an arbitrary contract."""
    r = (ref or "").strip().lower()
    if not r:
        return False
    name = (filename or "").lower()
    return r == (document_id or "").lower() or r == name or (r + ".pdf") == name


# ==============================================================================
# 2. BASE TOOL PROTOCOL
# ==============================================================================

class AgentTool(ABC):
    """Abstract contract for an agent tool."""

    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        pass

    @property
    @abstractmethod
    def input_schema(self) -> Type[BaseModel]:
        pass

    @abstractmethod
    def execute(self, args: BaseModel, context: Any) -> ToolResult:
        pass


# ==============================================================================
# 3. TOOL IMPLEMENTATIONS
# ==============================================================================

class SearchContractEvidenceTool(AgentTool):
    """Tool retrieving unstructured contractual evidence via Hybrid RRF + EvidenceResolver."""

    def __init__(self, retriever: Any, resolver: EvidenceResolver):
        self.retriever = retriever
        self.resolver = resolver

    @property
    def name(self) -> str:
        return "search_contract_evidence"

    @property
    def description(self) -> str:
        return "Retrieve and resolve contractual evidence spans with bounding boxes for a query."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return SearchEvidenceArgs

    def execute(self, args: SearchEvidenceArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_search_{int(t0*1000)}"

        try:
            # Check if retriever accepts retrieval_query from understanding context
            # Search with the question only: format words ("draft a memo", "as a table")
            # pull up passages that merely contain them.
            from src.rag.formats import search_query
            from src.rag.formats import topic_terms
            text = search_query(args.query)
            text = f"{text} {topic_terms(args.query, text)}".strip()
            retrieval_kwargs = {"query": text, "top_k": args.top_k, "filter_doc_ids": args.filter_doc_ids}
            if hasattr(self.retriever, "retrieve") and hasattr(context, "metadata"):
                und = context.metadata.get("understanding") if isinstance(context.metadata, dict) else None
                if und is not None and hasattr(self.retriever, "enable_adaptive_weights"):
                    from src.retrieval.adaptive import RetrievalQuery
                    retrieval_kwargs["retrieval_query"] = RetrievalQuery.from_understanding(und, target_document_ids=args.filter_doc_ids)

            candidates = self.retriever.retrieve(**retrieval_kwargs)
            chunks = [c for c, _ in candidates]
            bundle = self.resolver.create_evidence_bundle(query=args.query, retrieved_chunks=chunks)

            # Collect evidence references
            ev_refs = [
                EvidenceReference(
                    document_id=s.document_id,
                    filename=s.filename,
                    page_number=s.page_number,
                    block_id=s.block_id,
                    bbox=s.bbox,
                )
                for s in bundle.evidence_spans
            ]

            status = ToolStatus.SUCCESS if bundle.total_spans > 0 else ToolStatus.NO_RESULTS
            lat = (time.perf_counter() - t0) * 1000.0

            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=status,
                output=bundle,
                evidence=ev_refs,
                citations=bundle.citations,
                latency_ms=lat,
                metadata={"total_spans": bundle.total_spans, "is_fully_valid": bundle.is_fully_valid}
            )
        except Exception as e:
            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=ToolStatus.FAILURE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=str(e)
            )


class QueryContractGraphTool(AgentTool):
    """Tool querying the typed Contract Knowledge Graph for relational/multi-contract facts."""

    def __init__(self, query_engine: ContractGraphQueryEngine):
        self.query_engine = query_engine

    @property
    def name(self) -> str:
        return "query_contract_graph"

    @property
    def description(self) -> str:
        return "Execute deterministic relational queries against the Contract Knowledge Graph."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return QueryGraphArgs

    def execute(self, args: QueryGraphArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_graph_{int(t0*1000)}"

        try:
            qt = args.query_type
            p = args.param or ""
            items: List[QueryResultItem] = []

            if qt == "contracts_for_party":
                items = self.query_engine.get_contracts_for_party(p)
            elif qt == "parties_for_contract":
                items = self.query_engine.get_parties_for_contract(p)
            elif qt == "contracts_with_payment_term":
                items = self.query_engine.get_contracts_with_payment_term(p)
            elif qt == "contracts_with_renewal":
                items = self.query_engine.get_contracts_with_renewal()
            elif qt == "contracts_with_termination_notice":
                days = int(p) if p.isdigit() else None
                items = self.query_engine.get_contracts_with_termination_notice(days)
            elif qt == "contracts_with_governing_law":
                items = self.query_engine.get_contracts_with_governing_law(p or None)
            elif qt == "amendments_for_contract":
                items = self.query_engine.get_amendments_for_contract(p)
            elif qt == "obligations_for_party":
                items = self.query_engine.get_obligations_for_party(p)
            elif qt == "get_contract":
                c = self.query_engine.get_contract(p)
                if c:
                    items = [QueryResultItem(
                        entity_id=c.node_id,
                        entity_label=c.label,
                        entity_type=c.node_type.value,
                        contract_id=c.properties.get("document_id", p),
                        contract_filename=c.properties.get("filename", c.label),
                        matched_property="contract",
                        matched_value=c.label,
                        evidence=c.evidence,
                    )]
            else:
                return ToolResult(
                    call_id=call_id,
                    tool_name=self.name,
                    status=ToolStatus.INVALID_ARGUMENTS,
                    error_message=f"Unsupported query_type: '{qt}'",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            ev_refs = [i.evidence for i in items if i.evidence is not None]
            status = ToolStatus.SUCCESS if items else ToolStatus.NO_RESULTS

            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=status,
                output=items,
                evidence=ev_refs,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                metadata={"query_type": qt, "param": p, "count": len(items)}
            )
        except Exception as e:
            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=ToolStatus.FAILURE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=str(e)
            )


_OPENING = re.compile(r"\b(?:by\s+and\s+)?(?:between|among)\b|\bentered\s+into\b|\bmade\b[^.]{0,40}\b(?:as\s+of|on|this)\b|"
                      r"\bpart(?:y|ies)\b|\bdated\b", re.IGNORECASE)


def _opening_refs(documents: Any, intel: ContractIntelligence, limit: int = 3) -> List[EvidenceReference]:
    """The first paragraphs of a contract that introduce its parties and date."""
    doc = (documents or {}).get(intel.document_id) if isinstance(documents, dict) else None
    blocks = [b for page in getattr(doc, "pages", [])[:2] for b in page.blocks]
    return [b.to_evidence_ref(intel.filename) for b in blocks[:25] if _OPENING.search(b.normalized_text or "")][:limit]


class GetContractDetailsTool(AgentTool):
    """Tool returning verified structured contract intelligence."""

    def __init__(self, intel_map: Dict[str, ContractIntelligence]):
        self.intel_map = intel_map

    @property
    def name(self) -> str:
        return "get_contract_details"

    @property
    def description(self) -> str:
        return "Retrieve structured metadata, parties, governing law, and payment terms for a contract."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return GetContractDetailsArgs

    def execute(self, args: GetContractDetailsArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_details_{int(t0*1000)}"

        did = args.document_id.strip()
        intel = self.intel_map.get(did)
        if not intel:
            # Check by filename substring
            for k, v in self.intel_map.items():
                if _same_document(did, k, v.filename):
                    intel = v
                    break

        if not intel:
            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=ToolStatus.NO_RESULTS,
                error_message=f"No contract intelligence found for: '{did}'",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        ev_refs: List[EvidenceReference] = []
        if intel.effective_date.evidence:
            ev_refs.append(intel.effective_date.evidence)
        if intel.governing_law.evidence:
            ev_refs.append(intel.governing_law.evidence)
        for p in intel.parties:
            if p.evidence:
                ev_refs.append(p.evidence)
        if intel.payment_terms and intel.payment_terms.evidence:
            ev_refs.append(intel.payment_terms.evidence)
        if intel.termination_notice and intel.termination_notice.evidence:
            ev_refs.append(intel.termination_notice.evidence)
        for extra in (intel.renewal_language, intel.expiration_date):  # "does it renew?", "when does it end?"
            if extra.is_found and extra.evidence:
                ev_refs.append(extra.evidence)

        # Fewer than two parties, or no date, were recognised: the opening says who and when,
        # so the model reads it instead of being told that they are not stated.
        if len(intel.parties) < 2 or not intel.effective_date.is_found:
            seen = {r.block_id for r in ev_refs}
            ev_refs += [r for r in _opening_refs(getattr(context, "documents", None), intel) if r.block_id not in seen]

        data = {
            "document_id": intel.document_id,
            "filename": intel.filename,
            "contract_type": intel.contract_type.normalized_value,
            "parties": [{"name": p.name, "role": p.role, "jurisdiction": p.jurisdiction} for p in intel.parties],
            "effective_date": intel.effective_date.normalized_value,
            "expiration_date": intel.expiration_date.normalized_value,
            "governing_law": intel.governing_law.normalized_value,
            "payment_terms": intel.payment_terms.normalized_value.payment_type if (intel.payment_terms and intel.payment_terms.is_found and intel.payment_terms.normalized_value) else None,
            "termination_notice_days": intel.termination_notice.normalized_value.notice_days if (intel.termination_notice and intel.termination_notice.is_found and intel.termination_notice.normalized_value) else None,
            "renewal_language": intel.renewal_language.normalized_value if intel.renewal_language.is_found else None,
            "amendments_count": len(intel.amendment_facts),
        }

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=ToolStatus.SUCCESS,
            output=data,
            evidence=ev_refs,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"document_id": intel.document_id}
        )


class GetContractObligationsTool(AgentTool):
    """Tool retrieving operational commitments, preserving UNKNOWN completion status."""

    def __init__(self, obligations: List[ContractObligation]):
        self.obligations = obligations

    @property
    def name(self) -> str:
        return "get_contract_obligations"

    @property
    def description(self) -> str:
        return "Retrieve operational obligations, actors, actions, and temporal constraints."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return GetObligationsArgs

    ROLE_SYNONYMS = {
        "vendor": {"vendor", "supplier", "provider", "manufacturer", "contractor"},
        "supplier": {"supplier", "vendor", "provider", "manufacturer"},
        "manufacturer": {"manufacturer", "supplier", "vendor", "provider"},
        "customer": {"customer", "client", "buyer"},
        "client": {"client", "customer", "buyer"},
        "buyer": {"buyer", "customer", "client"},
        "seller": {"seller", "vendor", "supplier"},
    }

    def execute(self, args: GetObligationsArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_ob_{int(t0*1000)}"

        matched = self.obligations
        if args.document_id:
            did = args.document_id.lower().strip()
            matched = [o for o in matched if _same_document(did, o.evidence.document_id, o.evidence.filename)]

        if args.party_name:
            p_lower = args.party_name.lower().strip()
            
            # 1. Resolve role synonyms if party_name is a known role (e.g. 'vendor', 'supplier')
            target_role_terms = self.ROLE_SYNONYMS.get(p_lower, {p_lower})

            # 2. Derive dynamic party-to-role mappings from catalog or context intelligences
            entity_roles: Set[str] = set()
            role_entities: Set[str] = set()

            doc_id_key = args.document_id.lower().strip() if args.document_id else None
            
            # Check context catalog if available
            catalog = getattr(context, "catalog", None)
            if catalog and doc_id_key and hasattr(catalog, "roles") and doc_id_key in catalog.roles:
                doc_roles = catalog.roles[doc_id_key]
                for ent_name, canonical_role in doc_roles.items():
                    ent_key = ent_name.lower().strip()
                    role_str = canonical_role.value.lower()
                    syns = self.ROLE_SYNONYMS.get(role_str, {role_str})
                    if ent_key in p_lower or p_lower in ent_key:
                        entity_roles.update(syns)
                    if any(term in syns or term == role_str for term in target_role_terms):
                        role_entities.add(ent_key)
            elif context and hasattr(context, "intelligences") and doc_id_key:
                intel = context.intelligences.get(doc_id_key)
                if intel and intel.parties:
                    for p in intel.parties:
                        ent_key = p.name.lower().strip()
                        if ent_key in p_lower or p_lower in ent_key:
                            entity_roles.add(p_lower)

            def matches_party_or_role(o: ContractObligation) -> bool:
                actor_lower = o.actor.lower()
                cp_lower = o.counterparty.lower() if o.counterparty else ""

                # Direct match
                if p_lower in actor_lower or p_lower in cp_lower:
                    return True
                
                # Check role synonyms against actor/counterparty
                for term in target_role_terms:
                    if term in actor_lower or term in cp_lower:
                        return True

                # Check entity mapped roles
                for role in entity_roles:
                    if role in actor_lower or role in cp_lower:
                        return True

                # Check role mapped entities
                for ent in role_entities:
                    if ent in actor_lower or ent in cp_lower:
                        return True

                return False

            matched = [o for o in matched if matches_party_or_role(o)]

        if args.action_keyword:
            kw = args.action_keyword.lower().strip()
            matched = [o for o in matched if kw in o.action.lower() or kw in o.temporal.raw_expression.lower()]

        ev_refs = [o.evidence for o in matched]
        status = ToolStatus.SUCCESS if matched else ToolStatus.NO_RESULTS

        # Format output cleanly
        out_items = [
            {
                "obligation_id": o.obligation_id,
                "actor": o.actor,
                "action": o.action,
                "counterparty": o.counterparty,
                "temporal_type": o.temporal.temporal_type.value,
                "raw_expression": o.temporal.raw_expression,
                "status": o.status.value,  # UNKNOWN
                "document_id": o.evidence.document_id,
                "page_number": o.evidence.page_number,
            }
            for o in matched[:50]  # Cap response items safely
        ]

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=status,
            output=out_items,
            evidence=ev_refs,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"total_matched": len(matched)}
        )


class GetContractTimelineTool(AgentTool):
    """Tool retrieving lifecycle milestones without fabricating unresolved calendar dates."""

    def __init__(self, events: List[LifecycleEvent]):
        self.events = events

    @property
    def name(self) -> str:
        return "get_contract_timeline"

    @property
    def description(self) -> str:
        return "Retrieve contractual lifecycle milestones, renewal triggers, and notice deadlines."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return GetTimelineArgs

    def execute(self, args: GetTimelineArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_time_{int(t0*1000)}"

        matched = self.events
        if args.document_id:
            matched = [e for e in matched if _same_document(args.document_id, e.evidence.document_id, e.evidence.filename)]

        if args.event_type:
            et = args.event_type.lower().strip()
            matched = [e for e in matched if et in e.event_type.value.lower()]

        ev_refs = [e.evidence for e in matched]
        status = ToolStatus.SUCCESS if matched else ToolStatus.NO_RESULTS

        out_items = [
            {
                "event_id": e.event_id,
                "title": e.title,
                "event_type": e.event_type.value,
                "date_or_trigger": e.date_or_trigger,
                "is_fixed_date": e.is_fixed_date,
                "description": e.description,
                "document_id": e.evidence.document_id,
                "page_number": e.evidence.page_number,
            }
            for e in matched
        ]

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=status,
            output=out_items,
            evidence=ev_refs,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"total_matched": len(matched)}
        )


class GetContractAmendmentsTool(AgentTool):
    """Tool retrieving verified amendment modifications and parent relationships."""

    def __init__(self, intel_map: Dict[str, ContractIntelligence]):
        self.intel_map = intel_map

    @property
    def name(self) -> str:
        return "get_contract_amendments"

    @property
    def description(self) -> str:
        return "Retrieve amendment modifications, affected sections, and parent agreement links."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return GetAmendmentsArgs

    def execute(self, args: GetAmendmentsArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_amend_{int(t0*1000)}"

        results = []
        ev_refs: List[EvidenceReference] = []

        for doc_id, intel in self.intel_map.items():
            if intel.amendment_facts:
                for af in intel.amendment_facts:
                    results.append({
                        "amendment_doc_id": doc_id,
                        "amendment_filename": intel.filename,
                        "action": af.action,
                        "target_section": af.target_section,
                        "summary": af.summary,
                        "raw_text": af.raw_text,
                        "page_number": af.evidence.page_number,
                    })
                    ev_refs.append(af.evidence)

        if args.parent_document_id:
            pid = args.parent_document_id.lower()
            matching_amend_ids = set()
            catalog = getattr(context, "catalog", None) if context is not None else None
            links = dict(getattr(catalog, "parent_child_candidates", {}) or {}) if catalog is not None else {}
            for a_id, p_id in links.items():
                if p_id and p_id.lower() == pid:
                    matching_amend_ids.add(a_id)
            if matching_amend_ids:
                results = [r for r in results if r["amendment_doc_id"] in matching_amend_ids]
                ev_refs = [e for e in ev_refs if e.document_id in matching_amend_ids]

        if args.amendment_document_id:
            aid = args.amendment_document_id.lower()
            results = [r for r in results if aid in r["amendment_doc_id"].lower() or aid in r["amendment_filename"].lower()]
            ev_refs = [e for e in ev_refs if aid in e.document_id.lower() or aid in e.filename.lower()]

        status = ToolStatus.SUCCESS if results else ToolStatus.NO_RESULTS

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=status,
            output=results,
            evidence=ev_refs,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"total_modifications": len(results)},
        )


class CompareAmendmentsArgs(BaseModel):
    amendment_document_id: str
    parent_document_id: Optional[str] = None


class CompareContractAmendmentsTool(AgentTool):
    """Tool executing structured parent <-> amendment comparison."""

    def __init__(self, engine: Any):
        self.engine = engine

    @property
    def name(self) -> str:
        return "compare_contract_amendments"

    @property
    def description(self) -> str:
        return "Execute structured before/after amendment comparison, section alignment, and business impact analysis."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return CompareAmendmentsArgs

    def execute(self, args: CompareAmendmentsArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_compare_amend_{int(t0*1000)}"

        report = self.engine.compare_versions(
            amendment_doc_id=args.amendment_document_id,
            parent_doc_id=args.parent_document_id,
        )

        if not report:
            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=ToolStatus.NO_RESULTS,
                error_message=f"Could not resolve parent contract for amendment: '{args.amendment_document_id}'",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        ev_refs: List[EvidenceReference] = [report.resolution.evidence]
        for c in report.changes:
            ev_refs.append(c.amendment_evidence)
            if c.parent_evidence:
                ev_refs.append(c.parent_evidence)
        if report.full_force_evidence:
            ev_refs.append(report.full_force_evidence)

        # Deduplicate evidence refs
        dedup_refs = []
        seen = set()
        for e in ev_refs:
            key = (e.document_id, e.page_number, e.block_id)
            if key not in seen:
                seen.add(key)
                dedup_refs.append(e)

        data = {
            "parent_document_id": report.parent_doc_id,
            "parent_filename": report.parent_filename,
            "amendment_document_id": report.amendment_doc_id,
            "amendment_filename": report.amendment_filename,
            "resolution_confidence": report.resolution.resolution_confidence,
            "resolution_basis": report.resolution.resolution_basis,
            "total_modifications": report.total_modifications,
            "full_force_confirmed": report.full_force_confirmed,
            "preserved_provisions_summary": report.preserved_provisions_summary,
            "business_impact_items": report.business_impact_items,
            "changes": [
                {
                    "change_id": c.change_id,
                    "section_number": c.section_number,
                    "section_title": c.section_title,
                    "change_type": c.change_type.value,
                    "before_text": c.before_text,
                    "after_text": c.after_text,
                    "impact_summary": c.impact_summary,
                }
                for c in report.changes
            ],
        }

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=ToolStatus.SUCCESS,
            output=data,
            evidence=dedup_refs,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"modifications_count": len(report.changes)},
        )



def _block_text(context: Any, ref: EvidenceReference) -> str:
    """The clause a reference points to, for the source panel ("" when not loaded)."""
    doc = (getattr(context, "documents", None) or {}).get(ref.document_id)
    for page in (doc.pages if doc else []):
        if page.page_number == ref.page_number:
            return next((b.raw_text for b in page.blocks if b.block_id == ref.block_id), "")
    return ""


class CompareDocumentsTool(AgentTool):
    """Tool 8: Cross-document intelligence comparison.

    Builds a structured markdown difference table from ContractIntelligence
    metadata (parties, contract type, governing law, payment terms, dates,
    obligations, amendments). Bypasses RAG — uses pre-extracted structured data.
    """

    def __init__(self, intel_map: Dict[str, Any], obligations: List[Any]):
        self.intel_map = intel_map
        self.obligations = obligations

    @property
    def name(self) -> str:
        return "compare_documents"

    @property
    def description(self) -> str:
        return "Build a structured comparison / difference table across all loaded contracts using extracted intelligence."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return CompareDocumentsArgs

    def execute(self, args: CompareDocumentsArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_compare_{int(t0*1000)}"

        intel_map = self.intel_map
        # Prefer context's live intel if available
        if context and hasattr(context, "intelligences") and context.intelligences:
            intel_map = context.intelligences

        obligations = self.obligations
        if context and hasattr(context, "obligations") and context.obligations is not None:
            obligations = context.obligations

        if len(intel_map) < 2:
            return ToolResult(
                call_id=call_id,
                tool_name=self.name,
                status=ToolStatus.NO_RESULTS,
                output={"answer": "Only one contract is loaded. Upload at least two contracts to compare them."},
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        rows: List[Dict[str, str]] = []
        ev_refs: List[EvidenceReference] = []

        wanted = [d for d in args.document_ids if d in intel_map]
        for doc_id, intel in ((d, intel_map[d]) for d in (wanted or intel_map)):
            # Count obligations per document
            ob_count = sum(1 for ob in obligations if ob.evidence.document_id == doc_id)

            # Is this an amendment doc (has amendment_facts)?
            is_amendment = bool(intel.amendment_facts)

            # Resolve parties
            parties_str = "; ".join(p.name for p in intel.parties) if intel.parties else "—"

            # Resolve contract type
            ctype = intel.contract_type.raw_value if intel.contract_type.is_found else "—"

            # Resolve governing law
            gov = intel.governing_law.normalized_value if intel.governing_law.is_found else "—"

            # Resolve payment terms
            pt = intel.payment_terms.normalized_value if (intel.payment_terms and intel.payment_terms.is_found) else None
            pay = f"{pt.payment_days} days" if pt and pt.payment_days else (intel.payment_terms.raw_value if pt else "—")
            ren = str(intel.renewal_language.normalized_value or "") if intel.renewal_language.is_found else ""
            renewal = ("—" if not ren else "Mentioned; not shown to be automatic" if "not shown" in ren
                       else "By option or agreement" if "not automatic" in ren else "Automatic")
            tn = intel.termination_notice.normalized_value if (intel.termination_notice and intel.termination_notice.is_found) else None
            at_will = "—"
            if tn and "convenien" in (tn.termination_type or "").lower():
                at_will = f"Yes, {tn.notice_days} days' notice" if tn.notice_days else "Yes"

            # Resolve effective date
            eff = intel.effective_date.normalized_value if intel.effective_date.is_found else "—"

            # Resolve expiration date
            exp = intel.expiration_date.normalized_value if intel.expiration_date.is_found else "—"

            # Resolve amendment count
            amend_count = len(intel.amendment_facts) if intel.amendment_facts else 0
            doc_nature = "Amendment" if is_amendment else "Base Agreement"

            rows.append({
                "doc_id": doc_id,
                "filename": intel.filename or doc_id,
                "nature": doc_nature,
                "contract_type": ctype,
                "parties": parties_str,
                "governing_law": gov,
                "payment_terms": pay,
                "effective_date": eff,
                "expiration_date": exp,
                "renewal": renewal,
                "at_will": at_will,
                "obligations": str(ob_count),
                "amendment_modifications": str(amend_count) if amend_count else "—",
            })

            # Collect any intelligence-level evidence refs for provenance
            for field_val in [intel.contract_type, intel.governing_law, intel.payment_terms,
                               intel.effective_date, intel.expiration_date]:
                if hasattr(field_val, "is_found") and field_val.is_found and hasattr(field_val, "evidence") and field_val.evidence:
                    ev_refs.append(field_val.evidence)
        # Sources: the clause behind each field the table shows, one per contract and field.
        from src.evidence.models import EvidenceCitation

        # One row per contract; only the columns the question is about (a contract per
        # column does not fit on a screen once there are more than three).
        columns = [
            ("Governing law", "governing_law", r"\blaws?\b|jurisdiction|govern"),
            ("Payment terms", "payment_terms", r"\bpay|\bfees?\b|\bnet\b|invoice|price"),
            ("Effective date", "effective_date", r"effective|\bdates?\b|start|commenc"),
            ("End date", "expiration_date", r"expir|\bend\b|\bdates?\b|\bterm\b"),
            ("Renewal", "renewal", r"renew|extension|\bterm\b"),
            ("Ending without cause", "at_will", r"terminat|cancel|convenience|\bexit\b"),
            ("Parties", "parties", r"\bpart(?:y|ies)\b|\bwho\b"),
            ("Type", "contract_type", r"\btypes?\b|\bkind"),
        ]
        asked = [c for c in columns if re.search(c[2], args.question or "", re.I)]
        shown = asked or [c for c in columns if c[1] in ("contract_type", "governing_law", "payment_terms", "effective_date", "renewal", "at_will")]

        def cell(value: str) -> str:
            return " ".join(str(value).replace("|", "/").split()) if value and value != "—" else "Not stated"

        table = ["| Contract | " + " | ".join(c[0] for c in shown) + " |", "|" + "---|" * (len(shown) + 1)]
        for r in rows:
            name = re.sub(r"\.pdf$", "", r["filename"], flags=re.I)
            table.append(f"| {cell(name)} | " + " | ".join(cell(r[c[1]]) for c in shown) + " |")

        differing, notes = 0, []
        for label, key, _ in shown:
            values = [cell(r[key]) for r in rows]
            stated = [v for v in values if v != "Not stated"]
            differing += len({v.lower() for v in values}) > 1
            if key in ("governing_law", "payment_terms", "renewal", "at_will") and stated:
                from collections import Counter
                top = Counter(stated).most_common(3)
                notes.append(f"- **{label}:** " + ", ".join(f"{v} ({n})" for v, n in top)
                             + (f"; not stated in {len(values) - len(stated)}" if len(stated) < len(values) else ""))
        diff_count = differing
        total_attrs = len(shown)
        answer = (f"**{len(rows)} contracts compared** on the fields extracted from them. \"Not stated\" means no such "
                  f"clause was recognised, so check the contract before relying on it.\n\n" + "\n".join(table)
                  + ("\n\n### At a glance\n" + "\n".join(notes) if notes else ""))

        source_of = {"governing_law": "governing_law", "payment_terms": "payment_terms", "effective_date": "effective_date",
                     "expiration_date": "expiration_date", "renewal": "renewal_language", "at_will": "termination_notice"}
        citations, cited = [], set()
        for r in rows:
            for _, key, _ in shown:
                f = getattr(intel_map[r["doc_id"]], source_of.get(key, ""), None)
                ref = f.evidence if f is not None and f.is_found and r[key] != "—" else None
                if ref and (ref.document_id, ref.block_id) not in cited and len(citations) < 24:
                    cited.add((ref.document_id, ref.block_id))
                    citations.append(EvidenceCitation(document_id=ref.document_id, filename=ref.filename, page_number=ref.page_number,
                                                      block_id=ref.block_id, bbox=ref.bbox, is_valid=True,
                                                      snippet=_block_text(context, ref) or str(f.raw_value or "")))

        # Deduplicate ev_refs
        dedup = []
        seen: Set = set()
        for e in ev_refs:
            k = (e.document_id, e.page_number, e.block_id)
            if k not in seen:
                seen.add(k)
                dedup.append(e)

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=ToolStatus.SUCCESS,
            output={"answer": answer, "rows": rows, "diff_count": diff_count},
            evidence=dedup,
            citations=citations,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            metadata={"documents_compared": len(rows), "attributes_differing": diff_count},
        )


class BuildGroundedAnswerTool(AgentTool):
    """Tool executing grounded answer generation + Claim Verification."""

    def __init__(self, generator: GroundedAnswerGenerator):
        self.generator = generator

    @property
    def name(self) -> str:
        return "build_grounded_answer"

    @property
    def description(self) -> str:
        return "Generate grounded natural-language answer with independent claim verification."

    @property
    def input_schema(self) -> Type[BaseModel]:
        return BuildGroundedAnswerArgs

    def execute(self, args: BuildGroundedAnswerArgs, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        call_id = f"call_ground_{int(t0*1000)}"

        bundle = args.evidence_bundle
        if not bundle:
            # Create a minimal empty bundle if none was provided
            bundle = EvidenceBundle(
                query=args.query,
                retrieved_chunks=[],
                evidence_spans=[],
                citations=[],
                validation_reports=[],
                is_fully_valid=True,
                total_spans=0,
                valid_citations_count=0
            )

        # A contract that gives itself several dates: show the model all of them.
        from src.rag.repair import correction_note, dates_note, may_correct
        bundle, note = dates_note(args.query, bundle, getattr(context, "documents", None))
        from src.rag.items import items_note, overlooked, overlooked_note
        bundle, listed, look = items_note(args.query, bundle, getattr(context, "documents", None))
        note = "\n".join(x for x in (note, listed) if x)
        res = self._answer_and_check(args, bundle, note)
        status, cand = res["status"], res["cand"]
        corrected = False
        if may_correct(cand, status, res["report"]):
            # The checks say what is wrong ("the clause only restricts Party B"): let the
            # model correct that, and check the new answer as strictly as the first.
            again = self._answer_and_check(args, bundle, "\n".join(x for x in (note, correction_note(
                cand.answer_text, res["report"], res["claims"])) if x))
            corrected = again["cand"].answer_mode == "llm" and again["status"] not in (
                ClaimVerificationStatus.UNSUPPORTED, ClaimVerificationStatus.CONTRADICTED)
            if corrected:
                res = again
            try:
                from src.api.observability import metrics
                metrics.record_event("answer_corrected" if corrected else "answer_correction_failed")
            except Exception:
                pass
        rejected = (ClaimVerificationStatus.UNSUPPORTED, ClaimVerificationStatus.CONTRADICTED)
        if look is not None and res["cand"].answer_mode == "llm" and res["status"] not in rejected:
            # "Not stated" is a claim about the contract too: check it before it is shown.
            provider = getattr(self.generator, "provider", None)
            missed = overlooked(provider, res["cand"].answer_text, look, res["cand"].evidence_map)
            if missed:
                again = self._answer_and_check(args, bundle, "\n".join((note, overlooked_note(missed, look))))
                filled = again["cand"].answer_mode == "llm" and again["status"] not in rejected
                if filled:
                    res, corrected = again, True
                try:
                    from src.api.observability import metrics
                    metrics.record_event("item_gap_filled" if filled else "item_gap_not_filled")
                except Exception:
                    pass
        return self._result(args, res, corrected, call_id, t0)

    def _answer_and_check(self, args: BuildGroundedAnswerArgs, bundle: EvidenceBundle, note: str) -> Dict[str, Any]:
        """One answer from the model with all checks applied to it."""
        # 1. Synthesize candidate answer & claims
        cand = self.generator.generate(args.query, bundle, note=note) if note else self.generator.generate(query=args.query, bundle=bundle)
        from src.rag.verifier import without_gap_notes
        raw_answer, claims, evidence_map = cand.answer_text, without_gap_notes(cand.claims), cand.evidence_map

        # 2. Independently verify claims against evidence spans
        report = ClaimVerifier.verify_all_claims(claims=claims, evidence_map=evidence_map)

        # 2b. Meaning check: does each accepted claim follow from the clauses it cites?
        #     Runs only for live-model answers; it can only make the status stricter.
        from src.rag.judge import judge_answer
        from src.rag.verifier import apply_judge
        judge = None
        if cand.answer_mode == "llm":
            judge = judge_answer(getattr(self.generator, "provider", None), args.query,
                                 raw_answer, claims, evidence_map)
            if judge.ran:
                report = apply_judge(claims, report, judge.verdicts, judge.reasons, evidence_map)

        # 3. Keep citations only from claims that the verifier accepted (fully or partially)
        active_citations: List[EvidenceCitation] = []
        seen = set()
        for res in report.results:
            if res.is_supported or res.status == ClaimVerificationStatus.PARTIALLY_SUPPORTED:
                for cit in res.resolved_citations:
                    k = (cit.document_id, cit.page_number, cit.block_id)
                    if k not in seen:
                        active_citations.append(cit)
                        seen.add(k)

        from src.rag.generator import definitional_term
        from src.rag.verifier import decide_grounding_status
        status, is_insufficient = decide_grounding_status(
            raw_answer, report, is_definition=definitional_term(args.query) is not None,
            cited_text=" ".join(c.snippet or "" for c in active_citations),
        )
        if (judge is not None and judge.ran and status == ClaimVerificationStatus.SUPPORTED
                and (judge.unsupported_content or judge.answers_question is False)):
            # Every listed claim holds, but the answer says more than they do, or does
            # not answer what was asked: not a fully supported answer.
            status = ClaimVerificationStatus.PARTIALLY_SUPPORTED
        return {"cand": cand, "claims": claims, "report": report, "judge": judge, "status": status,
                "is_insufficient": is_insufficient, "citations": active_citations}

    def _result(self, args: BuildGroundedAnswerArgs, res: Dict[str, Any], corrected: bool, call_id: str, t0: float) -> ToolResult:
        cand, claims, report, judge = res["cand"], res["claims"], res["report"], res["judge"]
        status, is_insufficient, active_citations = res["status"], res["is_insufficient"], res["citations"]
        raw_answer = cand.answer_text
        # "Checked" means a model answer passed both the surface checks and the meaning
        # check. With the judge switched off, answers are never labelled checked.
        meaning_checked = bool(judge is not None and judge.ran)

        grounded_answer = GroundedAnswer(
            query=args.query,
            answer_text=raw_answer,
            claims=claims,
            citations=active_citations,
            verification_report=report,
            is_insufficient_evidence=is_insufficient,
            grounding_status=status,
            answer_mode=cand.answer_mode,
        )

        ev_refs = [
            EvidenceReference(
                document_id=c.document_id,
                filename=c.filename,
                page_number=c.page_number,
                block_id=c.block_id,
                bbox=c.bbox
            )
            for c in active_citations
        ]

        lat = (time.perf_counter() - t0) * 1000.0

        return ToolResult(
            call_id=call_id,
            tool_name=self.name,
            status=ToolStatus.SUCCESS,
            output=grounded_answer,
            evidence=ev_refs,
            citations=active_citations,
            latency_ms=lat,
            metadata={
                "grounding_status": status.value,
                "supported_claims": report.supported_claims,
                "total_claims": report.total_claims,
                "answer_mode": cand.answer_mode,
                "provider": cand.provider,
                "llm_error": cand.error,
                "generation_latency_ms": round(cand.latency_ms, 1),
                "meaning_checked": meaning_checked,
                "corrected_after_check": corrected,
                "judge": judge.summary() if judge is not None else None,
            }
        )


# ==============================================================================
# 4. TOOL REGISTRY
# ==============================================================================

class ToolRegistry:
    """Central registry providing typed tool lookup and execution."""

    def __init__(self):
        self._tools: Dict[str, AgentTool] = {}

    def register(self, tool: AgentTool) -> None:
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> Optional[AgentTool]:
        return self._tools.get(name)

    def list_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "schema": t.input_schema.schema()
            }
            for t in self._tools.values()
        ]

    def execute_tool(self, call: ToolCall, context: Any) -> ToolResult:
        t0 = time.perf_counter()
        tool = self._tools.get(call.tool_name)

        if not tool:
            return ToolResult(
                call_id=call.call_id or "unknown",
                tool_name=call.tool_name,
                status=ToolStatus.UNKNOWN_TOOL,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=f"Tool '{call.tool_name}' is not registered."
            )

        try:
            # Validate input against typed schema
            validated_args = tool.input_schema(**call.arguments)
        except ValidationError as ve:
            return ToolResult(
                call_id=call.call_id or "invalid_schema",
                tool_name=call.tool_name,
                status=ToolStatus.INVALID_ARGUMENTS,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=f"Invalid arguments for tool '{call.tool_name}': {ve.errors()}"
            )
        except Exception as e:
            return ToolResult(
                call_id=call.call_id or "invalid_schema",
                tool_name=call.tool_name,
                status=ToolStatus.INVALID_ARGUMENTS,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=str(e)
            )

        try:
            return tool.execute(validated_args, context)
        except Exception as e:  # a failing tool must degrade the answer, never crash the request
            logger.exception("Tool '%s' failed", call.tool_name)
            return ToolResult(
                call_id=call.call_id or "tool_failure",
                tool_name=call.tool_name,
                status=ToolStatus.FAILURE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=f"{type(e).__name__} in tool '{call.tool_name}'",
            )


# Tools the LLM planner may propose, with the argument models the executor validates.
# The planner's prompt is generated from this table, so it cannot advertise a tool or
# an argument the registry does not have.
PLANNER_TOOLS = {
    "search_contract_evidence": ("Search contract text for clauses, definitions, numbers or terms.", SearchEvidenceArgs),
    "get_contract_details": ("Structured metadata of one contract: parties, governing law, payment terms, dates.", GetContractDetailsArgs),
    "get_contract_obligations": ("Extracted obligations, optionally for one contract and one party or role.", GetObligationsArgs),
    "get_contract_timeline": ("Lifecycle milestones: effective and expiration dates, renewal and notice deadlines.", GetTimelineArgs),
    "get_contract_amendments": ("Amendment modifications and the agreement they amend.", GetAmendmentsArgs),
    "query_contract_graph": ("Cross-contract relationships. query_type is one of: " + ", ".join(GRAPH_QUERY_TYPES) + ".", QueryGraphArgs),
}
