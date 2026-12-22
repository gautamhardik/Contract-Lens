"""LLM Provider Abstraction and Generators for ContractLens.

Provides:
- BaseLLMProvider: Injectable interface for text/structured generation.
- FakeLLMProvider: Deterministic test provider returning programmed or grounded responses.
- GeminiLLMProvider: Optional live provider using Google GenAI SDK if credentials are present.
- GroundedAnswerGenerator: Formats EvidenceBundle, calls provider, and extracts structured claims.
"""

import json
import logging
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Tuple

from src.evidence.models import EvidenceBundle, EvidenceSpan
from src.rag.models import GroundedClaim, GroundedAnswer, ClaimVerificationStatus
from src.rag.prompts import SYSTEM_GROUNDING_PROMPT, SYSTEM_INLINE_PROMPT, format_evidence_for_prompt, build_rag_user_prompt

logger = logging.getLogger("contractlens.llm")


class LLMUnavailableError(RuntimeError):
    """Raised by a live provider when no answer could be obtained (network, quota, retired model)."""


class BaseLLMProvider(ABC):
    """Abstract interface for LLM synthesis in ContractLens."""

    is_live: bool = True

    @property
    def name(self) -> str:
        return type(self).__name__

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str, purpose: str = "answer", **kwargs) -> str:
        """Generate response string from system and user prompt."""
        pass


class FakeLLMProvider(BaseLLMProvider):
    """Deterministic, zero-cost fake provider for unit tests and offline evaluation."""

    is_live = False

    def __init__(self, canned_responses: Optional[Dict[str, str]] = None, default_mode: str = "smart_mock"):
        self.canned_responses = canned_responses or {}
        self.default_mode = default_mode
        self.call_history: List[Dict[str, str]] = []

    def set_response_for_query(self, query: str, response_json: str):
        self.canned_responses[query.strip().lower()] = response_json

    GENERAL_DEFINITIONS: Dict[str, str] = {
        "msa": "A Master Services Agreement (MSA) is a contract that establishes the overarching terms, conditions, and legal framework governing future transactions, work orders, or Statements of Work (SOWs) between parties.",
        "master services agreement": "A Master Services Agreement (MSA) is a contract that establishes the overarching terms, conditions, and legal framework governing future transactions, work orders, or Statements of Work (SOWs) between parties.",
        "nda": "A Non-Disclosure Agreement (NDA) is a legally binding contract in which parties agree not to disclose confidential information shared during business negotiations or operational partnerships.",
        "non-disclosure agreement": "A Non-Disclosure Agreement (NDA) is a legally binding contract in which parties agree not to disclose confidential information shared during business negotiations or operational partnerships.",
        "sow": "A Statement of Work (SOW) is a transactional document under an MSA that details the specific project scope, deliverables, timelines, milestones, and fees.",
        "statement of work": "A Statement of Work (SOW) is a transactional document under an MSA that details the specific project scope, deliverables, timelines, milestones, and fees.",
        "indemnification": "Indemnification is a contractual commitment where one party agrees to compensate and protect the other party against specified losses, liabilities, damages, or third-party legal claims.",
        "governing law": "A governing law clause designates which jurisdiction's laws will interpret the contract and control in the event of any dispute.",
        "force majeure": "Force majeure frees both parties from liability or contractual obligations when an extraordinary event or circumstance beyond their control (e.g., war, natural disaster, strike) prevents performance.",
        "sla": "A Service Level Agreement (SLA) defines the expected quality, uptime, responsiveness, and performance metrics that a service provider must deliver.",
    }

    def generate(self, system_prompt: str, user_prompt: str, purpose: str = "answer", **kwargs) -> str:
        self.call_history.append({"system": system_prompt, "user": user_prompt})

        # Check canned responses
        for query_key, resp in self.canned_responses.items():
            if query_key in user_prompt.lower():
                return resp

        # General definitions: only for purely definitional questions such as
        # "What is an NDA?" or "Define force majeure" - never for questions about a
        # specific contract ("What is the governing law of the Northwind MSA?").
        q_text = user_prompt.split("USER QUESTION:")[-1].split("\n")[0].strip().lower() if "USER QUESTION:" in user_prompt else user_prompt.lower()
        term = definitional_term(q_text)
        if term and term in self.GENERAL_DEFINITIONS:
            return json.dumps({"answer": self.GENERAL_DEFINITIONS[term], "claims": []})

        # Check for unanswerable signals or insufficient evidence
        if "no relevant contractual evidence found" in user_prompt.lower():
            return json.dumps({
                "answer": "The available contract evidence does not establish this.",
                "claims": []
            })

        # Smart mock: scans evidence blocks to formulate a grounded response referencing the matching evidence ID
        evidence_pattern = re.findall(r"\[(E\d+)\][^\n]*\n(.*?)(?=\n\[E\d+\]|\n===|$)", user_prompt, re.DOTALL)
        if evidence_pattern:
            question_part = user_prompt.split("QUESTION:")[-1].split("\n")[0].strip().lower() if "QUESTION:" in user_prompt else ""
            q_keywords = [w for w in re.findall(r"\b[a-zA-Z]{3,}\b", question_part) if w not in {"what", "which", "when", "where", "how", "the", "and", "for", "with", "this", "that", "does", "agreement", "contract"}]

            scored_matches = []
            for eid, ev_text in evidence_pattern:
                ev_lines = [l.strip() for l in ev_text.split("\n") if len(l.strip()) > 25]
                for line in ev_lines:
                    line_lower = line.lower()
                    score = sum(1 for kw in q_keywords if kw in line_lower)
                    # One shared word is not evidence that a line answers the question:
                    # with a longer question, require at least two before quoting it.
                    if score >= (2 if len(q_keywords) >= 4 else 1):
                        # Clean up punctuation
                        clean_line = line.strip().strip("-*• ")
                        if len(clean_line) > 30:
                            scored_matches.append((score, eid, clean_line))

            scored_matches.sort(key=lambda x: x[0], reverse=True)

            if scored_matches:
                selected_lines = []
                claims_list = []
                seen_texts = set()

                for score, eid, line in scored_matches[:4]:
                    # Extract complete meaningful clause statement, avoiding split on abbreviations like 'i.e.', 'e.g.', 'No.'
                    clean = line.strip().strip("-*• ")
                    # If line has multiple sentences, take the first complete one that is at least 30 chars
                    sentences = [s.strip() for s in re.split(r"(?<=[a-zA-Z0-9”\')\]])\.\s+", clean) if len(s.strip()) > 20]
                    sentence = sentences[0] if sentences else clean
                    if sentence and sentence not in seen_texts:
                        seen_texts.add(sentence)
                        if not sentence.endswith((".", ";", ":")):
                            sentence += "."
                        selected_lines.append(f"{sentence}")
                        claims_list.append({
                            "text": sentence,
                            "evidence_ids": [eid]
                        })

                if selected_lines:
                    answer_text = "\n\n".join(selected_lines)
                    return json.dumps({
                        "answer": answer_text,
                        "claims": claims_list
                    })

            # General / Conversational Overview fallback:
            # If user asks broad question ("what is the contract about", "summarize", "tell me about it")
            # and evidence spans exist, synthesize key identifying clauses rather than refusing.
            is_broad_overview = any(w in question_part for w in ["about", "summary", "summarize", "overview", "explain", "details", "scope", "cover", "tell me", "what is this"])
            if is_broad_overview or not q_keywords:
                top_overview_lines = []
                claims_list = []
                for eid, ev_text in evidence_pattern[:5]:
                    ev_lines = [l.strip().strip("-*• ") for l in ev_text.split("\n") if len(l.strip()) >= 25]
                    if ev_lines:
                        best_line = ev_lines[0]
                        sentences = [s.strip() for s in re.split(r"(?<=[a-zA-Z0-9”\')\]])\.\s+", best_line) if len(s.strip()) > 20]
                        sentence = sentences[0] if sentences else best_line
                        if not sentence.endswith((".", ";", ":")):
                            sentence += "."
                        top_overview_lines.append(f"{sentence}")
                        claims_list.append({"text": sentence, "evidence_ids": [eid]})

                if top_overview_lines:
                    intro = "Based on the contractual evidence, this agreement establishes the following core provisions and operational terms:"
                    answer_text = f"{intro}\n\n" + "\n\n".join(top_overview_lines)
                    return json.dumps({
                        "answer": answer_text,
                        "claims": claims_list
                    })

        return json.dumps({
            "answer": "The available contract evidence does not establish this.",
            "claims": []
        })


_DEFINITION_PATTERNS = (
    r"^(?:what\s+is|what's|whats)\s+(?:a|an)\s+(.+?)\??$",
    r"^(?:what\s+is|what's)\s+(force majeure|indemnification|governing law|indemnity)\??$",
    r"^define\s+(?:a|an|the)?\s*(.+?)\??$",
    r"^what\s+does\s+(?:a|an|the)?\s*(.+?)\s+mean\??$",
    r"^(?:meaning|definition)\s+of\s+(?:a|an|the)?\s*(.+?)\??$",
)


def definitional_term(question: str) -> Optional[str]:
    """Return the term if `question` only asks for a general definition, else None."""
    q = re.sub(r"\s+", " ", question.strip().lower())
    for pat in _DEFINITION_PATTERNS:
        m = re.match(pat, q)
        if m:
            term = m.group(1).strip(" ?.")
            if len(term.split()) <= 4:
                return term
    return None


class GeminiLLMProvider(BaseLLMProvider):
    """Production provider using Google Gemini API if GEMINI_API_KEY is available."""

    def __init__(self, model_name: str = "gemini-1.5-flash", api_key: Optional[str] = None):
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")

    def generate(self, system_prompt: str, user_prompt: str, purpose: str = "answer", **kwargs) -> str:
        if not self.api_key:
            raise LLMUnavailableError("GEMINI_API_KEY not found in environment.")

        # Lazy import google.genai to avoid mandatory external dependency in tests
        try:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=self.api_key)
            response = client.models.generate_content(
                model=self.model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    temperature=0.0,
                )
            )
            return response.text
        except ImportError:
            import google.generativeai as genai_legacy
            genai_legacy.configure(api_key=self.api_key)
            model = genai_legacy.GenerativeModel(
                model_name=self.model_name,
                system_instruction=system_prompt,
                generation_config={"response_mime_type": "application/json", "temperature": 0.0}
            )
            resp = model.generate_content(user_prompt)
            return resp.text


class FailoverLLMProvider(BaseLLMProvider):
    """Ask `primary`; if it cannot answer (outage, open circuit, rate limit), ask
    `backup` with whatever time the request has left. `name` reports the provider
    that produced the last answer on this thread, so answers are attributed honestly."""

    is_live = True

    def __init__(self, primary: BaseLLMProvider, backup: BaseLLMProvider):
        self.primary = primary
        self.backup = backup
        self._last = threading.local()

    @property
    def name(self) -> str:
        return getattr(self._last, "name", None) or self.primary.name

    def generate(self, system_prompt: str, user_prompt: str, purpose: str = "answer", **kwargs) -> str:
        from src.rag import resilience
        # An ordinary answer takes 5-15 s: when the first provider has not answered by then
        # it is stalled, and the backup is quicker than waiting out the full limit.
        first = dict(kwargs)
        if hasattr(self.primary, "timeout_seconds"):
            from src.rag import draft
            if purpose == "answer" and draft.active():
                # Streaming: the limit is for the first words, which take 1-3 s.
                first["max_seconds"] = float(os.environ.get("NVIDIA_FIRST_WORDS_SECONDS") or 12)
            elif purpose == "judge":  # a short reply, usually 1-8 s
                first["max_seconds"] = float(os.environ.get("NVIDIA_JUDGE_TIMEOUT_SECONDS") or 14)
            elif "ANSWER FORMAT" not in user_prompt:
                first["max_seconds"] = float(os.environ.get("NVIDIA_QUICK_TIMEOUT_SECONDS") or 22)
        try:
            text = self.primary.generate(system_prompt, user_prompt, purpose=purpose, **first)
            self._last.name = self.primary.name
            return text
        except LLMUnavailableError as primary_error:
            # A dropped connection (no network for a moment) fails both providers at once
            # and usually passes: wait briefly and ask the first one again.
            if "getaddrinfo" in str(primary_error) or "forcibly closed" in str(primary_error) or "Connection reset" in str(primary_error):
                left = resilience.remaining()
                if not resilience.cancelled() and (left is None or left > 30):
                    import time as _time
                    _time.sleep(float(os.environ.get("CONTRACTLENS_RECONNECT_SECONDS") or 4))
                    try:
                        text = self.primary.generate(system_prompt, user_prompt, purpose=purpose, **kwargs)
                        self._last.name = self.primary.name
                        return text
                    except LLMUnavailableError as again:
                        primary_error = again
            if resilience.cancelled() or (resilience.remaining() is not None and resilience.remaining() < 5):
                raise
            logger.warning("%s could not answer (%s); asking the backup %s.",
                           self.primary.name, str(primary_error)[:160], self.backup.name)
            try:
                from src.api.observability import metrics
                metrics.record_event("llm_backup_used")
            except Exception:
                pass
            try:
                text = self.backup.generate(system_prompt, user_prompt, purpose=purpose, **kwargs)
            except LLMUnavailableError as backup_error:
                raise LLMUnavailableError(f"{primary_error}; backup: {backup_error}") from backup_error
            self._last.name = self.backup.name
            return text

    def check_model(self, ttl_seconds: float = 600.0) -> Dict[str, Any]:
        result = dict(self.primary.check_model(ttl_seconds)) if hasattr(self.primary, "check_model") else {}
        if hasattr(self.backup, "check_model"):
            result["backup"] = self.backup.check_model(ttl_seconds)
        return result


def get_default_llm_provider() -> BaseLLMProvider:
    """Factory creating the best available production LLM provider.

    Precedence:
    1. NvidiaNIMProvider (if NVIDIA_API_KEY is present or LLM_PROVIDER=nvidia), with
       OpenRouterProvider as its backup when OPENROUTER_API_KEY is set
       (CONTRACTLENS_LLM_BACKUP=off disables the backup)
    2. OpenRouterProvider alone (LLM_PROVIDER=openrouter, or only OPENROUTER_API_KEY set)
    3. GeminiLLMProvider (if GEMINI_API_KEY is present or LLM_PROVIDER=gemini)
    4. FakeLLMProvider (offline deterministic mode)
    """
    provider_type = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if provider_type in ("none", "offline", "fake", "deterministic"):
        return FakeLLMProvider()

    has_openrouter = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    backup_on = os.environ.get("CONTRACTLENS_LLM_BACKUP", "on").strip().lower() not in ("off", "false", "0", "no")

    if provider_type == "openrouter":
        from src.rag.nvidia_provider import OpenRouterProvider
        return OpenRouterProvider()

    if provider_type == "nvidia" or os.environ.get("NVIDIA_API_KEY"):
        try:
            from src.rag.nvidia_provider import NvidiaNIMProvider, OpenRouterProvider
            if has_openrouter and backup_on:
                # With a backup, one try on NVIDIA's (often overloaded) free API, then
                # the backup: retries there cost 30-60 s per answer (measured 2026-12-22).
                # NVIDIA_MAX_ATTEMPTS / NVIDIA_TIMEOUT_SECONDS still override.
                primary = NvidiaNIMProvider(
                    max_retries=int(os.environ.get("NVIDIA_MAX_ATTEMPTS") or 1),
                    timeout_seconds=float(os.environ.get("NVIDIA_TIMEOUT_SECONDS") or 40))
                return FailoverLLMProvider(primary, OpenRouterProvider())
            primary = NvidiaNIMProvider()
            return primary
        except Exception:
            pass

    if has_openrouter and not provider_type:
        from src.rag.nvidia_provider import OpenRouterProvider
        return OpenRouterProvider()

    if provider_type == "gemini" or os.environ.get("GEMINI_API_KEY"):
        try:
            return GeminiLLMProvider()
        except Exception:
            pass

    return FakeLLMProvider()


# One id, or a run of ids joined by commas / "and" / "through": "[E2], [E5]".
_EVIDENCE_ID = re.compile(r"\s*\[E\d+\](?:\s*(?:,|;|and|&|-|–|—|through|to)\s*\[E\d+\])*")
# Ids written without brackets, inside brackets: "(E1–E8)", "(E2, E5)".
_BARE_ID_PARENS = re.compile(r"\s*\(\s*E\d+(?:\s*(?:,|;|and|&|-|–|—|through|to)\s*E\d+)*\s*\)")
# What is left of "([E1] through [E8])" or "([E2], [E5])" once the ids are gone.
_EMPTY_PARENS = re.compile(r"\s*\(\s*(?:(?:through|to|and|or|&|-|–|—|,|;)\s*)*\)")


_ID_ONLY_CELL = re.compile(r"^\s*\[?E\d+\]?(?:\s*(?:,|;|/|&|and)\s*\[?E\d+\]?)*\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> List[str]:
    row = line.strip()
    row = row[1:] if row.startswith("|") else row
    row = row[:-1] if row.endswith("|") else row
    return [c.strip() for c in row.split("|")]


def drop_empty_table_columns(text: str) -> str:
    """Remove markdown-table columns that are empty in every body row (an "Evidence"
    column whose [E#] ids were stripped, for example)."""
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                j += 1
            header = _cells(lines[i])
            # a cell holding only evidence ids ("E4", "E2, E5") carries nothing for the reader
            body = [["" if _ID_ONLY_CELL.match(c) else c for c in _cells(r)] for r in lines[i + 2:j]]
            keep = [c for c in range(len(header)) if not body or any(c < len(r) and r[c] for r in body)]
            if body and 0 < len(keep) <= len(header):
                out.append("| " + " | ".join(header[c] for c in keep) + " |")
                out.append("|" + "---|" * len(keep))
                out += ["| " + " | ".join(r[c] if c < len(r) else "" for c in keep) + " |" for r in body]
            else:
                out += lines[i:j]
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _split_id_lists(text: str) -> str:
    """"[E1, E2]" and "[E1-E3]" -> "[E1], [E2]" and "[E1], [E2], [E3]"."""
    def spread(m: "re.Match[str]") -> str:
        ids: List[str] = []
        for part in re.split(r"[,;&]|\band\b", m.group(1)):
            n = [int(x) for x in re.findall(r"\d+", part)]
            if n:
                ids += [f"[E{i}]" for i in (range(n[0], n[-1] + 1) if 0 <= n[-1] - n[0] < 20 else n)]
        return ", ".join(ids)

    return re.sub(r"\[(E\d+(?:\s*(?:,|;|&|and|-|\u2013)\s*E?\d+)+)\]", spread, text)


_SENTENCE_END = re.compile(r"(?<=[.!?])[*\"\u201d)]*\s+(?=[A-Z*\"\u201c(\[$\d])")
_IDS_AFTER_STOP = re.compile(r"([.!?][*\"\u201d]*)\s*(\[E\d+\](?:[\s,;]*\[E\d+\])*)\.?(?=\s+[A-Z*\"\u201c(\[$\d]|\s*$)")


_LOCATION_HEAD = re.compile(r"^\W*(?:sections?|clauses?|articles?|pages?|sources?|ref(?:erence)?s?|evidence|citations?)(?:\s*\(.*\))?\W*$", re.I)
_PLAIN_HEAD = re.compile(r"^\W*(?:details?|values?|descriptions?|summary|answer|provision|terms?|information|what\s+it\s+says)\W*$", re.I)


def _row_statements(heads: List[str], cells: List[str]) -> List[str]:
    """What a table row says, without what is not a statement about the contract: the
    column with section numbers, a column title like "Detail", and "not stated" cells.
    When each cell cites its own passages (a comparison), each is checked on its own."""
    from src.rag.items import is_gap
    ids = lambda t: re.findall(r"\[E\d+\]", t)  # noqa: E731
    label, parts = cells[0], []
    for h, c in list(zip(heads, cells))[1:]:
        if c and not _ID_ONLY_CELL.match(c) and not _LOCATION_HEAD.match(h) and not is_gap(strip_evidence_ids(c)):
            parts.append(c if not h or _PLAIN_HEAD.match(h) else f"{h}: {c}")
    if not parts:
        return [] if len(cells) > 1 else cells
    if len(parts) > 1 and all(ids(p) for p in parts):
        return [f"{strip_evidence_ids(label)}; {p}" for p in parts]
    return ["; ".join([label, *parts]) + " " + " ".join(ids(" ".join(cells)))]


def claims_from_answer(answer: str) -> List[GroundedClaim]:
    """The statements to check, read from the answer: each sentence, bullet or table row
    that cites passages. Sentences before a citation on the same line are checked with it.
    A statement without any citation is left to the meaning check, which rejects answers
    that say more than the clauses do."""
    claims: List[GroundedClaim] = []

    def add(text: str) -> None:
        ids = list(dict.fromkeys(re.findall(r"\[(E\d+)\]", text)))
        text = re.sub(r"\*\*|__|`", "", strip_evidence_ids(text)).strip()
        if ids and re.search(r"[^\W_]", text):
            claims.append(GroundedClaim(claim_id=f"claim_{len(claims) + 1}", text=text, evidence_ids=ids))

    lines = _split_id_lists(answer or "").split("\n")
    header: Optional[List[str]] = None
    for i, line in enumerate(lines):
        if line.strip().startswith("|"):
            if _TABLE_SEP.match(line):
                continue
            if i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
                header = _cells(line)
                continue
            cells = _cells(line)
            heads = header if header and len(header) == len(cells) else [""] * len(cells)
            for row in _row_statements(heads, cells):
                add(row)
            continue
        header = None
        body = re.sub(r"^\s*(?:>\s*|#{1,6}\s+|[-*\u2022]\s+(?:\[[ xX]\]\s*)?|\d{1,2}[.)]\s+)+", "", line)
        body = _IDS_AFTER_STOP.sub(lambda m: f" {m.group(2)}{m.group(1)}", body)
        held = ""
        for sentence in _SENTENCE_END.split(body):
            held = f"{held} {sentence}".strip()
            if re.search(r"\[E\d+\]", sentence):
                add(held)
                held = ""
    return claims


def strip_evidence_ids(text: str) -> str:
    """Remove the model's [E#] passage ids (the UI shows citations separately) and
    the empty brackets or connectors they leave behind."""
    text = _split_id_lists(text)
    # "[E3] states that ...": the id is the subject of the sentence, so put a word there.
    text = re.sub(r"(^|[.!?:]\s+|\n)\[E\d+\](?=\s+(?:states?|provides?|says?|specif(?:y|ies)|requires?|sets?|describes?|lists?|shows?|gives?|contains?)\b)",
                  r"\1The contract", text)
    text = _EVIDENCE_ID.sub("", text)
    text = _BARE_ID_PARENS.sub("", text)
    text = _EMPTY_PARENS.sub("", text)
    return re.sub(r"[ \t]+([.,;:])", r"\1", text).strip()


class CandidateAnswer:
    """Result of answer synthesis (before verification)."""

    __slots__ = ("answer_text", "claims", "evidence_map", "latency_ms", "answer_mode", "provider", "error")

    def __init__(self, answer_text, claims, evidence_map, latency_ms, answer_mode, provider, error=None):
        self.answer_text = answer_text
        self.claims = claims
        self.evidence_map = evidence_map
        self.latency_ms = latency_ms
        self.answer_mode = answer_mode  # "llm" | "offline" | "fallback"
        self.provider = provider
        self.error = error


class GroundedAnswerGenerator:
    """Orchestrates structured LLM answer generation from an EvidenceBundle."""

    def __init__(self, provider: BaseLLMProvider, fallback: Optional[BaseLLMProvider] = None):
        self.provider = provider
        self.fallback = fallback or FakeLLMProvider()

    def generate_candidate_answer(
        self,
        query: str,
        bundle: EvidenceBundle,
    ) -> Tuple[str, List[GroundedClaim], Dict[str, EvidenceSpan], float]:
        """Backward-compatible tuple form of `generate`."""
        c = self.generate(query, bundle)
        return c.answer_text, c.claims, c.evidence_map, c.latency_ms

    def generate(self, query: str, bundle: EvidenceBundle, note: str = "") -> CandidateAnswer:
        """`note`: an instruction for this question only (src/rag/repair.py), added to the prompt."""
        start_time = time.perf_counter()
        formatted_evidence, evidence_map = format_evidence_for_prompt(bundle, query=query)
        mode = "llm" if getattr(self.provider, "is_live", True) else "offline"
        # Write each fact once: the claims to check are read from the cited sentences.
        from src.rag.formats import needs_listed_claims
        listed_prompt = build_rag_user_prompt(query, formatted_evidence, note=note)
        inline = mode == "llm" and not needs_listed_claims(query)
        system_prompt = SYSTEM_INLINE_PROMPT if inline else SYSTEM_GROUNDING_PROMPT
        user_prompt = build_rag_user_prompt(query, formatted_evidence, inline_claims=True, note=note) if inline else listed_prompt
        error = None
        # A requested format (table, memo, report ...) is mostly rewriting: ask for it
        # without hidden reasoning, which otherwise used the whole token budget on long
        # formatted answers and returned nothing (observed 2026-12-22).
        from src.rag.formats import format_instruction
        kwargs = {"thinking": False} if (mode == "llm" and format_instruction(query)) else {}
        try:
            raw_output = self.provider.generate(system_prompt, user_prompt, **kwargs)
            if mode == "llm" and not _has_answer_json(raw_output):
                # Free text instead of the answer object (usually the model thinking
                # aloud). Ask once more; if it still is not an answer, do not present it.
                raw_output = self.provider.generate(system_prompt, user_prompt, **kwargs)
                if not _has_answer_json(raw_output):
                    raise LLMUnavailableError("model did not return an answer object")
            if inline and evidence_map and _states_uncited_facts(query, raw_output):
                # Nothing to check it by: ask for the answer with its claims listed.
                again = self.provider.generate(SYSTEM_GROUNDING_PROMPT, listed_prompt, **kwargs)
                if _has_answer_json(again):
                    raw_output = again
            if mode == "llm":
                from src.rag.formats import missing_structure
                draft, draft_claims = parse_answer_payload(raw_output)
                gap = missing_structure(query, draft) if draft_claims else None
                if gap:
                    # e.g. "The following points ..." with the table left out. Ask once more.
                    again = self.provider.generate(
                        system_prompt, f"{user_prompt}\n\nYour previous draft left out {gap}. "
                        "Return the full JSON again with it inside \"answer\".", **kwargs)
                    if _has_answer_json(again) and not missing_structure(query, parse_answer_payload(again)[0]):
                        raw_output = again
                    elif "table" in gap:
                        from src.rag.formats import table_from_claims
                        raw_output = json.dumps({
                            "answer": f"{draft.strip()}\n\n{table_from_claims(draft_claims, evidence_map)}",
                            "claims": [{"text": c.text, "evidence_ids": c.evidence_ids} for c in draft_claims]})
        except Exception as e:  # live LLM unavailable: answer extractively and say so
            error = f"{type(e).__name__}: {e}"[:300]
            mode = "fallback"
            raw_output = self.fallback.generate(SYSTEM_GROUNDING_PROMPT, listed_prompt)

        answer_text, claims = parse_answer_payload(raw_output)
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        return CandidateAnswer(answer_text, claims, evidence_map, latency_ms, mode,
                               getattr(self.provider, "name", type(self.provider).__name__), error)


def _states_uncited_facts(query: str, raw_output: str) -> bool:
    from src.rag.verifier import REFUSAL_PHRASES
    answer, claims = parse_answer_payload(raw_output)
    return bool(answer) and not claims and definitional_term(query) is None \
        and not any(p in answer.lower() for p in REFUSAL_PHRASES)


def _has_answer_json(raw_output: str) -> bool:
    return bool(re.search(r'"answer"\s*:', raw_output or ""))


def parse_answer_payload(raw_output: str) -> Tuple[str, List[GroundedClaim]]:
    """Parse the model's JSON answer; tolerate fences, preambles and truncation."""
    answer_text = ""
    claims: List[GroundedClaim] = []
    parsed = None
    try:
        from src.rag.nvidia_provider import extract_json_object
        obj = extract_json_object(raw_output, required_key="answer")
        if obj:
            parsed = json.loads(obj)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        answer_text = str(parsed.get("answer", "")).strip()
        for idx, c in enumerate(parsed.get("claims", []) or [], start=1):
            if isinstance(c, dict):
                text = str(c.get("text", "")).strip()
                eids = c.get("evidence_ids", []) or []
            elif isinstance(c, str):
                text = c.strip()
                eids = re.findall(r"\[(E\d+)\]", text)
            else:
                continue
            if text:
                clean = [str(e).replace("[", "").replace("]", "").strip().upper() for e in eids if str(e).strip()]
                claims.append(GroundedClaim(claim_id=f"claim_{idx}", text=text, evidence_ids=clean))
    else:
        raw = (raw_output or "").strip()
        m = re.search(r'"answer"\s*:\s*"((?:[^"\\]|\\.)*)', raw)
        if m:
            try:
                answer_text = json.loads(f'"{m.group(1)}"')
            except Exception:
                answer_text = m.group(1).replace('\\"', '"').replace("\\n", "\n")
            if not raw.rstrip().endswith("}"):  # the reply stopped mid-object: say so
                answer_text = answer_text.rstrip() + "\n\n_(This answer reached the length limit and may be incomplete.)_"
        else:
            answer_text = raw

    # Claims cited inline only ("... [E2]") when the claims array is missing
    if not claims and answer_text:
        claims = claims_from_answer(answer_text)

    from src.rag.formats import repair_csv, unroll_steps
    answer_text = unroll_steps(repair_csv(drop_empty_table_columns(strip_evidence_ids(answer_text or ""))))
    return answer_text, claims
