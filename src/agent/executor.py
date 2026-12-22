"""Agent Executor and Multi-Step Orchestrator for ContractLens.

Enforces execution invariants:
1. MAX_STEPS = 6, MAX_TOOL_CALLS = 6, MAX_RETRIES = 1
2. Provenance preservation: Every fact and evidence span is propagated to final verification
3. No private chain-of-thought in AgentTrace: Records tool inputs, outputs, and status only
4. Controlled grounding bridge: Synthesizes final answers exclusively through grounded answer generation
"""

import re
import time
from typing import List, Dict, Any, Optional

from src.models.canonical import EvidenceReference
from src.evidence.models import EvidenceBundle, EvidenceSpan, EvidenceCitation
from src.rag.models import ClaimVerificationStatus, VerificationReport, GroundedAnswer
from src.agent.models import (
    ToolCall,
    ToolResult,
    ToolStatus,
    AgentStep,
    AgentTrace,
    AgentResponse,
    AgentRouteCategory,
)
from src.agent.tools import ToolRegistry, BuildGroundedAnswerArgs, _block_text
from src.graph.query import QueryResultItem


def merge_grounding_spans(accumulated_spans: List[EvidenceSpan], passage_spans: List[EvidenceSpan]) -> List[EvidenceSpan]:
    """Structured-fact spans first, then every span of the retrieved passages.

    A structured span that only repeats a block already inside a retrieved passage is
    dropped: the passage carries the same text with its context. Doing it the other
    way round removed the block from its passage, and when the structured spans were
    then capped the clause that answered the question never reached the model.
    """
    passage_ids = {id(sp) for sp in passage_spans}
    passage_text = {
        (sp.document_id, sp.page_number, sp.block_id): (sp.raw_text or "").strip()
        for sp in passage_spans
    }
    merged: List[EvidenceSpan] = []
    seen = set()
    for sp in accumulated_spans:
        if id(sp) in passage_ids:
            continue
        key = (sp.document_id, sp.page_number, sp.block_id)
        text = (sp.raw_text or "").strip()
        if (key, text) in seen or (key in passage_text and text and text in passage_text[key]):
            continue
        seen.add((key, text))
        merged.append(sp)
    seen_passage = set()
    for sp in passage_spans:
        key = (sp.document_id, sp.page_number, sp.block_id)
        if key in seen_passage:
            continue
        seen_passage.add(key)
        merged.append(sp)
    return merged


_LIST_TITLES = {
    "contracts_with_renewal": ("renew automatically", "renews automatically"),
    "contracts_with_termination_notice": ("state a termination notice period", "states a termination notice period"),
    "contracts_with_governing_law": ("state a governing law", "states a governing law"),
}


def _contract_list(query: str, call: ToolCall, res: ToolResult, context: Any = None):
    """"Which contracts renew automatically?" -> every contract by name, with its clause.

    A list of names comes straight from the extracted facts: the model tended to count
    them ("nine contracts") and leave the names out. None for other lookups, or when the
    question also asks for a format or an explanation."""
    kind = call.arguments.get("query_type")
    items = res.output if isinstance(res.output, list) else []
    if kind not in _LIST_TITLES or not items or not isinstance(items[0], QueryResultItem):
        return None
    from src.rag.formats import format_instruction
    if format_instruction(query) or re.search(r"\b(?:why|how|explain|risk)\b", query, re.IGNORECASE):
        return None
    rows, citations = {}, []
    for it in items:
        if it.contract_id not in rows:
            rows[it.contract_id] = it
            ev = it.evidence
            if ev:
                citations.append(EvidenceCitation(document_id=ev.document_id, filename=ev.filename, page_number=ev.page_number,
                                                  block_id=ev.block_id, bbox=ev.bbox, is_valid=True,
                                                  snippet=_block_text(context, ev) or str(it.matched_value or "")))
    many, one = _LIST_TITLES[kind]
    param = call.arguments.get("param")
    if kind == "contracts_with_governing_law" and param:
        many, one = f"are governed by {param} law", f"is governed by {param} law"
    n = len(rows)
    lines = []
    for it in rows.values():
        name = re.sub(r"\.pdf$", "", it.contract_filename or it.contract_id, flags=re.IGNORECASE)
        page = f" (page {it.evidence.page_number})" if it.evidence else ""
        detail = ""
        if kind == "contracts_with_termination_notice":
            detail = f": {it.matched_value} days"
        elif kind == "contracts_with_governing_law" and not param:
            detail = f": {it.matched_value}"
        lines.append(f"- **{name}**{detail}{page}")
    text = (f"**{n} contract{'s' if n != 1 else ''} {many if n != 1 else one}:**\n\n" + "\n".join(lines)
            + "\n\nThis list comes from the clauses the app recognised. A contract that words it unusually may be missing.")
    return text, citations


def _merge_bundles(first: Optional[EvidenceBundle], second: EvidenceBundle) -> EvidenceBundle:
    """Passages of two searches, taken in turn, so each contract compared keeps its best ones."""
    if first is None or not first.retrieved_chunks:
        return second
    from itertools import chain, zip_longest
    chunks, ids = [], set()
    for c in chain.from_iterable(zip_longest(first.retrieved_chunks, second.retrieved_chunks)):
        if c is not None and c.chunk_id not in ids:
            ids.add(c.chunk_id)
            chunks.append(c)
    spans = {(sp.document_id, sp.block_id, (sp.metadata or {}).get("source_chunk_id")): sp
             for sp in list(first.evidence_spans) + list(second.evidence_spans)}
    return second.model_copy(update={"retrieved_chunks": chunks, "evidence_spans": list(spans.values()),
                                     "total_spans": len(spans), "citations": list(first.citations) + list(second.citations)})


def _found_an_answer(result: ToolResult) -> bool:
    """True when the grounded answer says something the clauses at least partly support."""
    out = result.output
    return isinstance(out, GroundedAnswer) and not out.is_insufficient_evidence and out.grounding_status in (
        ClaimVerificationStatus.SUPPORTED, ClaimVerificationStatus.PARTIALLY_SUPPORTED,
        ClaimVerificationStatus.GENERAL_KNOWLEDGE)


class AgentExecutor:
    """Safe, bounded tool execution engine for ContractLens."""

    MAX_STEPS = 6
    MAX_TOOL_CALLS = 6
    MAX_RETRIES = 1

    def __init__(self, registry: ToolRegistry):
        self.registry = registry

    def _second_look(self, query, plan_calls, first_bundle, ground_res, context, step_callback):
        """Before saying one contract does not answer the question, search it once more
        with the words contracts use for the subject, reading passages not seen yet.

        Returns ((tool call, result), second grounded answer) or None when no second
        look is due. The caller keeps the first answer unless the second one holds up."""
        from src.env import env, env_float
        from src.rag import resilience
        from src.retrieval.clause_terms import second_search_query
        if env("CONTRACTLENS_SECOND_LOOK", "on").lower() in ("off", "0", "false", "no"):
            return None
        first = ground_res.output if isinstance(ground_res.output, GroundedAnswer) else None
        if first is None or first.answer_mode != "llm" or first_bundle is None or _found_an_answer(ground_res):
            return None
        searches = [c.arguments.get("filter_doc_ids") for c in plan_calls if c.tool_name == "search_contract_evidence"]
        scope = searches[0] if len(searches) == 1 else None  # a comparison searched several contracts
        left = resilience.remaining()
        if not scope or len(scope) != 1 or resilience.cancelled() or (
                left is not None and left < env_float("CONTRACTLENS_SECOND_LOOK_MIN_SECONDS", 35.0)):
            return None
        terms = second_search_query(query)
        if not terms:
            return None
        if callable(step_callback):
            try:
                step_callback("search_contract_evidence", "Not found yet: searching the contract again with other wording")
            except Exception:
                pass
        call = ToolCall(tool_name="search_contract_evidence", call_id="call_second_look",
                        arguments={"query": terms, "top_k": 14, "filter_doc_ids": scope})
        res = self.registry.execute_tool(call, context)
        if not isinstance(res.output, EvidenceBundle):
            return None
        seen = {c.chunk_id for c in first_bundle.retrieved_chunks or []}
        fresh = [c for c in res.output.retrieved_chunks if c.chunk_id not in seen][:6]
        if not fresh:
            return None
        # New passages first, then the best of the first search: the answer may need both.
        keep = fresh + list(first_bundle.retrieved_chunks or [])[:3]
        ids = {c.chunk_id for c in keep}
        spans = [sp for sp in list(res.output.evidence_spans) + list(first_bundle.evidence_spans)
                 if (sp.metadata or {}).get("source_chunk_id") in ids]
        unique = {((sp.metadata or {}).get("source_chunk_id"), sp.block_id): sp for sp in spans}
        bundle = res.output.model_copy(update={
            "query": query, "retrieved_chunks": keep, "evidence_spans": list(unique.values()),
            "total_spans": len(unique)})
        second = self.registry.execute_tool(ToolCall(
            tool_name="build_grounded_answer", call_id="call_second_grounding",
            arguments={"query": query, "evidence_bundle": bundle, "graph_results": []}), context)
        try:
            from src.api.observability import metrics
            metrics.record_event("second_look_found" if _found_an_answer(second) else "second_look_nothing")
        except Exception:
            pass
        return (call, res), second

    def execute_plan(
        self,
        query: str,
        route: AgentRouteCategory,
        plan_calls: List[ToolCall],
        context: Any = None,
        step_callback: Optional[Any] = None,
    ) -> AgentResponse:
        """Execute a list of planned tool calls under strict guardrails."""
        start_exec = time.perf_counter()
        steps: List[AgentStep] = []
        accumulated_evidence: List[EvidenceReference] = []
        accumulated_citations: List[EvidenceCitation] = []
        accumulated_spans: List[EvidenceSpan] = []
        active_bundle: Optional[EvidenceBundle] = None
        graph_results: List[QueryResultItem] = []

        calls_executed = 0
        step_number = 1
        tool_failures: List[Dict[str, Any]] = []  # reported in the response metadata

        for call in plan_calls:
            # Generate human-readable action label
            raw_summary = call.arguments.pop("_action_summary", None)
            if raw_summary:
                action_label = raw_summary
            elif call.tool_name == "search_contract_evidence":
                action_label = f"Searching evidence: '{call.arguments.get('query', query)[:45]}'"
            elif call.tool_name == "get_contract_details":
                action_label = f"Checking metadata for {call.arguments.get('document_id', 'contract')}"
            elif call.tool_name == "get_contract_obligations":
                action_label = f"Extracting obligations for {call.arguments.get('party_name') or 'parties'}"
            elif call.tool_name == "get_contract_timeline":
                action_label = f"Checking milestones & expiration for {call.arguments.get('document_id', 'contract')}"
            elif call.tool_name == "compare_contract_amendments":
                action_label = f"Comparing amendment {call.arguments.get('amendment_doc_id')} with parent {call.arguments.get('parent_doc_id')}"
            elif call.tool_name == "query_contract_graph":
                action_label = f"Traversing Knowledge Graph for {call.arguments.get('param', 'entities')}"
            else:
                action_label = f"Executing {call.tool_name}"

            if step_callback and callable(step_callback):
                try:
                    step_callback(call.tool_name, action_label)
                except Exception:
                    pass

            # Check hard limits
            if calls_executed >= self.MAX_TOOL_CALLS or step_number > self.MAX_STEPS:
                step = AgentStep(
                    step_number=step_number,
                    tool_call=call,
                    result=ToolResult(
                        call_id=call.call_id or f"call_{step_number}",
                        tool_name=call.tool_name,
                        status=ToolStatus.LIMIT_EXCEEDED,
                        error_message="Maximum tool execution limit exceeded."
                    ),
                    action_summary="Execution limit reached"
                )
                steps.append(step)
                break

            # Execute tool safely
            res: ToolResult = self.registry.execute_tool(call, context)
            calls_executed += 1
            if res.status not in (ToolStatus.SUCCESS, ToolStatus.NO_RESULTS):
                tool_failures.append({"tool": call.tool_name, "status": res.status.value,
                                      "error": (res.error_message or "")[:200]})

            # Accumulate evidence and citations
            if res.evidence:
                accumulated_evidence.extend(res.evidence)
            if res.citations:
                accumulated_citations.extend(res.citations)

            # Short-circuit for compare_documents: the tool builds a complete structured answer directly
            if res.tool_name == "compare_documents" and res.status == ToolStatus.SUCCESS and isinstance(res.output, dict) and "answer" in res.output:
                steps.append(AgentStep(step_number=step_number, tool_call=call, result=res))
                total_lat = (time.perf_counter() - start_exec) * 1000.0
                trace = AgentTrace(
                    query=query,
                    route=route,
                    steps=steps,
                    total_latency_ms=total_lat,
                    total_tool_calls=len(steps)
                )
                # Structured comparison built from extracted fields. Its cells point to
                # source clauses but no cell was checked against them, so it is at most
                # "partially supported", never "supported".
                cmp_citations = list(res.citations or [])
                return AgentResponse(
                    query=query,
                    answer=res.output["answer"],
                    grounding_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED if cmp_citations else ClaimVerificationStatus.UNSUPPORTED,
                    citations=cmp_citations,
                    trace=trace,
                    is_insufficient_evidence=False,
                    metadata={"total_steps": len(steps), "comparison": True, "answer_mode": "structured",
                          # Built from extracted fields; no claim in the table was checked.
                          "answers_question_checked": False, "verified": False}
                )

            listed = _contract_list(query, call, res, context)
            if listed is not None and len(plan_calls) == 1:
                answer_text, list_citations = listed
                steps.append(AgentStep(step_number=step_number, tool_call=call, result=res))
                return AgentResponse(
                    query=query, answer=answer_text,
                    grounding_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, citations=list_citations,
                    trace=AgentTrace(query=query, route=route, steps=steps, total_tool_calls=len(steps),
                                     total_latency_ms=(time.perf_counter() - start_exec) * 1000.0),
                    is_insufficient_evidence=False,
                    metadata={"total_steps": len(steps), "answer_mode": "structured",
                              "answers_question_checked": False, "verified": False})

            # Check specific tool outputs
            if isinstance(res.output, EvidenceBundle):
                active_bundle = _merge_bundles(active_bundle, res.output)
                accumulated_spans.extend(res.output.evidence_spans)
            elif isinstance(res.output, list) and res.output and isinstance(res.output[0], QueryResultItem):
                graph_results.extend(res.output)
                # Convert graph QueryResultItems to EvidenceSpans for grounding
                for item in res.output:
                    if item.evidence:
                        span = EvidenceSpan(
                            document_id=item.evidence.document_id,
                            filename=item.evidence.filename,
                            page_number=item.evidence.page_number,
                            block_id=item.evidence.block_id,
                            reading_order=0,
                            raw_text=f"{item.entity_label}: {item.matched_property} = {item.matched_value}",
                            normalized_text=f"{item.entity_label}: {item.matched_property} = {item.matched_value}",
                            bbox=item.evidence.bbox,
                            block_type="fact",
                            is_table=False
                        )
                        accumulated_spans.append(span)
            elif res.tool_name in ("get_contract_obligations", "get_contract_timeline", "get_contract_details", "get_contract_amendments", "compare_contract_amendments") and res.evidence:
                # Convert structured facts and commitments into evidence spans
                for idx, ev in enumerate(res.evidence):
                    # Attempt to resolve verbatim text from canonical document block
                    block_text = None
                    if context and hasattr(context, "documents"):
                        doc = context.documents.get(ev.document_id)
                        if doc:
                            for page in doc.pages:
                                if page.page_number == ev.page_number:
                                    for blk in page.blocks:
                                        if blk.block_id == ev.block_id:
                                            block_text = blk.raw_text
                                            break
                                    if block_text:
                                        break

                    if block_text:
                        span_text = block_text
                    else:
                        if isinstance(res.output, list) and idx < len(res.output):
                            item_dict = res.output[idx]
                            desc = item_dict.get("action") or item_dict.get("summary") or item_dict.get("description") or item_dict.get("title") or str(item_dict)
                        elif isinstance(res.output, dict):
                            desc = res.output.get("preserved_provisions_summary") or f"{res.output.get('contract_type')}: Payment terms {res.output.get('payment_terms')}, Governing law {res.output.get('governing_law')}"
                        else:
                            desc = "Contractual obligation or amendment modification"
                        span_text = f"{desc} in {ev.filename}"
                    
                    span = EvidenceSpan(
                        document_id=ev.document_id,
                        filename=ev.filename,
                        page_number=ev.page_number,
                        block_id=ev.block_id,
                        reading_order=0,
                        raw_text=span_text,
                        normalized_text=span_text,
                        bbox=ev.bbox,
                        block_type="fact",
                        is_table=False
                    )
                    accumulated_spans.append(span)

            steps.append(AgentStep(step_number=step_number, tool_call=call, result=res))
            step_number += 1

        # Synthesize final answer via build_grounded_answer tool.
        # Merge structured-fact spans (details, obligations, timeline, graph) with
        # retrieved clause spans; previously the structured spans were dropped
        # whenever a search had also run.
        grounding_bundle = None
        if active_bundle is not None:
            merged_spans = merge_grounding_spans(accumulated_spans, active_bundle.evidence_spans)
            grounding_bundle = active_bundle.model_copy(update={
                "evidence_spans": merged_spans,
                "total_spans": len(merged_spans),
            })
        if not grounding_bundle:
            # Assemble bundle from accumulated spans and citations
            grounding_bundle = EvidenceBundle(
                query=query,
                retrieved_chunks=[],
                evidence_spans=accumulated_spans,
                citations=accumulated_citations,
                validation_reports=[],
                is_fully_valid=bool(accumulated_spans) and all(c.is_valid for c in accumulated_citations),
                total_spans=len(accumulated_spans),
                valid_citations_count=len(accumulated_citations)
            )

        ground_call = ToolCall(
            tool_name="build_grounded_answer",
            arguments={"query": query, "evidence_bundle": grounding_bundle, "graph_results": graph_results},
            call_id="call_final_grounding"
        )
        ground_res: ToolResult = self.registry.execute_tool(ground_call, context)
        steps.append(AgentStep(step_number=step_number, tool_call=ground_call, result=ground_res))
        second = self._second_look(query, plan_calls, active_bundle, ground_res, context, step_callback)
        if second is not None:
            search_step, second_res = second
            steps.append(AgentStep(step_number=step_number + 1, tool_call=search_step[0], result=search_step[1]))
            if _found_an_answer(second_res):
                ground_res = second_res
                steps.append(AgentStep(step_number=step_number + 2, tool_call=ground_call, result=second_res))

        total_lat = (time.perf_counter() - start_exec) * 1000.0

        trace = AgentTrace(
            query=query,
            route=route,
            steps=steps,
            total_latency_ms=total_lat,
            total_tool_calls=len(steps)
        )

        final_grounded: Optional[GroundedAnswer] = ground_res.output if isinstance(ground_res.output, GroundedAnswer) else None

        if final_grounded:
            answer_text = final_grounded.answer_text
            withheld = False
            # An LLM answer whose claims could not be checked against the cited clauses
            # (or that the clauses contradict) is not shown as if it were an answer.
            if final_grounded.answer_mode == "llm" and final_grounded.grounding_status in (
                ClaimVerificationStatus.UNSUPPORTED, ClaimVerificationStatus.CONTRADICTED,
            ):
                withheld = True
                answer_text = (
                    "I could not verify an answer against the contract text, so none is shown. "
                    "The closest clauses found are cited below for you to review."
                    if final_grounded.citations else
                    # Nothing cited at all: usually the question is not about these contracts.
                    "I couldn't find an answer to that in the loaded contracts. Try naming the contract, or ask about "
                    "a term such as payment, notice, renewal, liability or governing law."
                )
            return AgentResponse(
                query=query,
                answer=answer_text,
                grounding_status=final_grounded.grounding_status,
                citations=final_grounded.citations,
                trace=trace,
                verification_report=final_grounded.verification_report,
                is_insufficient_evidence=final_grounded.is_insufficient_evidence,
                metadata={
                    "total_steps": len(steps),
                    "answer_mode": final_grounded.answer_mode,
                    # Extractive answers (no LLM, or the LLM failed) are verbatim quotes:
                    # the text is in the contract, but nothing checked that it answers
                    # the question. "supported" then only means "quoted accurately".
                    "answers_question_checked": final_grounded.answer_mode == "llm",
                    # True only when a language model answered and every claim was checked
                    # against a cited clause. Clients should show anything else as unverified.
                    "verified": final_grounded.answer_mode == "llm"
                                and final_grounded.grounding_status == ClaimVerificationStatus.SUPPORTED
                                and bool((ground_res.metadata or {}).get("meaning_checked")),
                    "answer_withheld": withheld,
                    "tool_failures": tool_failures,
                    **{k: v for k, v in (ground_res.metadata or {}).items() if k in ("provider", "llm_error", "generation_latency_ms", "meaning_checked", "judge", "corrected_after_check")},
                }
            )
        else:
            return AgentResponse(
                query=query,
                answer="The available contract evidence does not establish this.",
                grounding_status=ClaimVerificationStatus.INSUFFICIENT_EVIDENCE,
                citations=[],
                trace=trace,
                is_insufficient_evidence=True,
                metadata={"error": ground_res.error_message or "Grounding failure"}
            )
