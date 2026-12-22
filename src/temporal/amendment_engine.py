"""Amendment Intelligence Engine for ContractLens.

Resolves parent-amendment pairs, aligns sections, structures before/after facts,
classifies contractual deltas, models full-force preservation clauses,
and produces grounded, conservative business impact reports with dual provenance.
"""

import re
import time
from typing import List, Dict, Any, Optional, Tuple

from src.models.canonical import CanonicalDocument, CanonicalBlock, EvidenceReference
from src.models.intelligence import ContractIntelligence, AmendmentFact
from src.models.amendment import (
    AmendmentChangeType,
    AmendmentResolution,
    StructuredAmendmentChange,
    VersionComparisonReport,
)


def _section_ref(sec_key: str) -> "re.Pattern[str]":
    """'Section 3' or a leading '3.' / '3 ' for section 3, but not 13.1, 3.2 or Section 30."""
    k = re.escape(sec_key)
    return re.compile(rf"(?:\bSection\s+{k}(?!\d)(?!\.\d)|^\s*{k}(?:\.(?!\d)|\s))", re.IGNORECASE)


_NOISE_TYPES = {"sec_noise", "exhibit_marker", "header", "footer", "page_number"}
_FOOTNOTE = re.compile(r"^(?:\[\*+\]\s*)*Information in this section has been omitted|^\d{1,4}$|^Page\s+\d+", re.IGNORECASE)
_SECTION_START = re.compile(r"^[\"\u201c\u201d]?(?:Section\s+|Article\s+)?(\d{1,2}(?:\.\d{1,3})*)\.?\s+(?=[\"\u201cA-Z])", re.IGNORECASE)
_CLOSING = re.compile(r"\bIN WITNESS WHEREOF\b|\bremain\s+(?:unchanged\s+and\s+)?in\s+full\s+force\s+and\s+effect", re.IGNORECASE)
# What precedes the new wording: "... and the following shall be inserted in lieu thereof:"
_LEAD_IN = re.compile(r"^.{0,400}?(?:in\s+lieu\s+thereof|as\s+follows|the\s+following(?:\s+\w+){0,6}?(?:\s*\([^)]*\))?|replaced\s+(?:by|with))\s*:\s*", re.IGNORECASE | re.DOTALL)
_MAX_TEXT = 4000


def _flow(doc: CanonicalDocument) -> List[CanonicalBlock]:
    """The contract's own text in reading order: no page furniture or filing footnotes."""
    out = []
    for page in doc.pages:
        for b in sorted(page.blocks, key=lambda x: x.reading_order):
            kind = getattr(b.block_type, "value", str(b.block_type)).lower()
            text = (b.normalized_text or "").strip()
            if text and kind not in _NOISE_TYPES and not _FOOTNOTE.search(text):
                out.append(b)
    return out


def _clip(parts: List[str]) -> str:
    text = "\n".join(p.strip() for p in parts if p and p.strip())
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT].rsplit(" ", 1)[0] + " [... continues in the document]"


def _section_text(blocks: List[CanonicalBlock], key: str) -> Tuple[Optional[CanonicalBlock], Optional[str]]:
    """A whole numbered section: its heading block and everything up to the next section
    that is not part of it. A table of contents lists the number too, so the longest
    candidate wins."""
    want = tuple(int(x) for x in key.split("."))
    best: Tuple[Optional[CanonicalBlock], Optional[str]] = (None, None)
    for i, b in enumerate(blocks):
        m = _SECTION_START.match(b.normalized_text.strip())
        if not m or m.group(1) != key:
            continue
        parts = [b.normalized_text]
        for nxt in blocks[i + 1:]:
            n = _SECTION_START.match(nxt.normalized_text.strip())
            if n:
                num = tuple(int(x) for x in n.group(1).split("."))
                # a later number; a smaller one is a list inside this section
                if num[:len(want)] != want and num > want and num[0] <= want[0] + 5:
                    break
            if "IN WITNESS WHEREOF" in nxt.normalized_text:
                break
            parts.append(nxt.normalized_text)
            if sum(map(len, parts)) > _MAX_TEXT:
                break
        text = _clip(parts)
        if best[1] is None or len(text) > len(best[1]):
            best = (b, text)
    return best


def _title_of(text: Optional[str], key: str) -> Optional[str]:
    m = re.search(rf"(?:^|[\"\u201c])\s*(?:Section\s+)?{re.escape(key)}\.?\s+([A-Z][A-Za-z&,/ '\-]{{2,60}}?)\s*(?:[.:\n\"\u201d]|$)", text or "")
    return m.group(1).strip() if m else None


def _new_wording(blocks: List[CanonicalBlock], block_id: str, section: str) -> Optional[str]:
    """The text an amendment puts in place of (or adds to) `section`: from its instruction
    to the next instruction, the closing clause or the signatures."""
    from src.ingestion.extractor import ContractIntelligenceExtractor as X
    at = next((i for i, b in enumerate(blocks) if b.block_id == block_id), None)
    if at is None:
        return None
    norm = lambda x: re.sub(r"\s+", "", x).lower()
    parts: List[str] = []
    for i, b in enumerate(blocks[at:]):
        t = b.normalized_text
        marks = sorted((m.start(), m.group(1)) for rx in (X.AMEND_REPLACE, X.AMEND_ADD) for m in rx.finditer(t))
        if i == 0:
            start = next((p for p, sec in marks if norm(sec) == norm(section)), None)
            if start is None:
                return None
            end = min((p for p, _ in marks if p > start), default=len(t))
            parts.append(t[start:end])
            if end < len(t):
                break
            continue
        stop = min([p for p, _ in marks] + [m.start() for m in [_CLOSING.search(t)] if m], default=None)
        if stop is not None:
            head = re.sub(r"(?:^|\s)\(?\w{1,3}[.)]\s*$", "", t[:stop])  # "4." belongs to the next instruction
            # a closing sentence starts before its "remain in full force" words
            if not marks:
                head = head[:max(head.rfind(". "), 0)]
            if not re.fullmatch(r"\W*\w{0,3}\W*", head):  # more than a stray "5"
                parts.append(head)
            break
        parts.append(t)
        if sum(map(len, parts)) > _MAX_TEXT:
            break
    text = "\n".join(p for p in parts if p.strip())
    new = _LEAD_IN.sub("", text, count=1).strip()
    return _clip([new.strip("\u201c\u201d\" \n")]) if new else None


class AmendmentIntelligenceEngine:
    """Deterministic comparison engine analyzing contractual amendments against parent agreements."""

    @staticmethod
    def describe_impact(change_type: "AmendmentChangeType", section_label: str, section_title: str) -> str:
        """Plain description of a change, built only from what was extracted."""
        where = section_label if section_title in ("", "General", section_label) else f"{section_label} ({section_title})"
        if change_type == AmendmentChangeType.ADD_COVERAGE:
            return f"Coverage added in {where}."
        if change_type == AmendmentChangeType.CONFIRM_FULL_FORCE:
            return "Terms not amended remain in full force and effect."
        return f"{where} replaced by the amendment text."

    def __init__(
        self,
        canonical_docs: Dict[str, CanonicalDocument],
        intel_map: Dict[str, ContractIntelligence],
    ):
        self.canonical_docs = canonical_docs
        self.intel_map = intel_map

    def resolve_parent(self, amendment_doc_id: str) -> Optional[AmendmentResolution]:
        """Deterministically resolve the parent agreement for an amendment via composite scoring."""
        aid = amendment_doc_id.lower().strip()
        amend_doc = self.canonical_docs.get(aid)
        amend_intel = self.intel_map.get(aid)

        if not amend_doc or not amend_intel:
            # Fallback search by filename substring
            for k, doc in self.canonical_docs.items():
                if aid in k.lower() or aid in doc.filename.lower():
                    aid = k
                    amend_doc = doc
                    amend_intel = self.intel_map.get(k)
                    break

        if not amend_doc or not amend_intel:
            return None

        # Delegate to CompositeAmendmentResolver for multi-signal candidate scoring
        from src.catalog.catalog import CompositeAmendmentResolver
        parent_id, telemetry = CompositeAmendmentResolver.resolve_parent_candidate(
            amend_doc_id=aid,
            documents=self.canonical_docs,
            intelligences=self.intel_map,
        )

        if not parent_id:
            return None

        parent_doc = self.canonical_docs.get(parent_id)
        if not parent_doc:
            return None

        # Recital that names the amended agreement: a block in the first pages that
        # mentions amending and refers to an agreement by name.
        recital_evidence = None
        parent_words = {w for w in re.findall(r"[a-z]{4,}", parent_doc.filename.lower())
                        if w not in ("agreement", "amendment", "contract")}
        for p in amend_doc.pages[:2]:
            for b in p.blocks:
                t = b.normalized_text
                tl = t.lower()
                if "amend" in tl and re.search(r"\bagreement\b", tl) and (
                        not parent_words or any(w in tl for w in parent_words)):
                    recital_evidence = b.to_evidence_ref(amend_doc.filename)
                    break
            if recital_evidence:
                break

        primary_ev = recital_evidence or (
            amend_doc.pages[0].blocks[0].to_evidence_ref(amend_doc.filename)
            if amend_doc.pages and amend_doc.pages[0].blocks
            else EvidenceReference(document_id=aid, filename=amend_doc.filename, page_number=1)
        )

        return AmendmentResolution(
            amendment_doc_id=aid,
            amendment_filename=amend_doc.filename,
            parent_doc_id=parent_id,
            parent_filename=parent_doc.filename,
            resolution_confidence=float(telemetry.get("top_score", 0.95)),
            resolution_basis="composite_candidate_scoring",
            evidence=primary_ev,
            metadata=telemetry,
        )

    def align_sections(
        self,
        parent_doc_id: str,
        amendment_doc_id: str,
    ) -> List[StructuredAmendmentChange]:
        """Align amendment changes with corresponding parent agreement sections."""
        parent_doc = self.canonical_docs.get(parent_doc_id)
        amend_intel = self.intel_map.get(amendment_doc_id)
        amend_doc = self.canonical_docs.get(amendment_doc_id)

        if not parent_doc or not amend_intel:
            return []

        changes: List[StructuredAmendmentChange] = []

        parent_flow = _flow(parent_doc)
        amend_flow = _flow(amend_doc) if amend_doc else []

        # Process each amendment fact from intelligence
        change_idx = 1
        for af in amend_intel.amendment_facts:
            sec_raw = af.target_section
            sec_num_m = re.search(r'([0-9\.]+)', sec_raw)
            sec_key = sec_num_m.group(1) if sec_num_m else "general"

            # Determine change type
            change_type = AmendmentChangeType.DELETE_AND_REPLACE
            if af.action == "ADD_COVERAGE":
                change_type = AmendmentChangeType.ADD_COVERAGE
            elif af.action == "CONFIRM_FULL_FORCE":
                change_type = AmendmentChangeType.CONFIRM_FULL_FORCE

            # Find parent section text & evidence
            parent_ev = None
            before_text = None
            sec_title = "General"

            if sec_key != "general":
                sec_key = sec_key.strip(".")
                heading, before_text = _section_text(parent_flow, sec_key)
                if heading is None:
                    # Not a numbered heading: the first block that refers to the section.
                    sec_rx = _section_ref(sec_key)
                    heading = next((b for b in parent_flow if sec_rx.search(b.normalized_text)), None)
                    before_text = heading.normalized_text if heading else None
                if heading is not None:
                    parent_ev = heading.to_evidence_ref(parent_doc.filename)

            # The new wording; the instruction itself when no text follows it.
            after_text = af.raw_text
            if change_type != AmendmentChangeType.CONFIRM_FULL_FORCE and af.evidence:
                after_text = _new_wording(amend_flow, af.evidence.block_id, sec_raw) or af.raw_text
            if sec_key != "general":
                sec_title = _title_of(before_text, sec_key) or _title_of(after_text, sec_key) or f"Section {sec_key}"

            impact = self.describe_impact(change_type, sec_raw, sec_title)

            changes.append(StructuredAmendmentChange(
                change_id=f"change_{change_idx:02d}",
                section_number=sec_raw,
                section_title=sec_title,
                change_type=change_type,
                before_text=before_text,
                after_text=after_text,
                amendment_raw_text=af.raw_text,
                impact_summary=impact,
                parent_evidence=parent_ev,
                amendment_evidence=af.evidence,
                # Only a replaced section is superseded; added coverage adds to the parent.
                is_superseded=(change_type == AmendmentChangeType.DELETE_AND_REPLACE),
            ))
            change_idx += 1

        return changes

    def compare_versions(
        self,
        amendment_doc_id: str,
        parent_doc_id: Optional[str] = None,
    ) -> Optional[VersionComparisonReport]:
        """Generate a complete VersionComparisonReport for an amendment."""
        res = None
        if parent_doc_id:
            parent_doc = self.canonical_docs.get(parent_doc_id)
            amend_doc = self.canonical_docs.get(amendment_doc_id)
            if parent_doc and amend_doc:
                res = AmendmentResolution(
                    amendment_doc_id=amendment_doc_id,
                    amendment_filename=amend_doc.filename,
                    parent_doc_id=parent_doc_id,
                    parent_filename=parent_doc.filename,
                    resolution_confidence=1.0,
                    resolution_basis="explicit_argument",
                    evidence=amend_doc.pages[0].blocks[0].to_evidence_ref(amend_doc.filename) if amend_doc.pages and amend_doc.pages[0].blocks else EvidenceReference(document_id=amendment_doc_id, filename=amend_doc.filename, page_number=1),
                )

        if not res:
            res = self.resolve_parent(amendment_doc_id)

        if not res:
            return None

        changes = self.align_sections(res.parent_doc_id, res.amendment_doc_id)

        # Check full force clause
        full_force = False
        full_force_ev = None
        for c in changes:
            if c.change_type == AmendmentChangeType.CONFIRM_FULL_FORCE:
                full_force = True
                full_force_ev = c.amendment_evidence
                break

        # Grounded business impact summaries
        impact_items = [
            f"{c.section_number} ({c.section_title}): {c.impact_summary}"
            for c in changes
            if c.change_type != AmendmentChangeType.CONFIRM_FULL_FORCE
        ]
        if full_force:
            impact_items.append("Preservation: All other provisions of the base agreement remain in full force and effect.")

        return VersionComparisonReport(
            parent_doc_id=res.parent_doc_id,
            parent_filename=res.parent_filename,
            amendment_doc_id=res.amendment_doc_id,
            amendment_filename=res.amendment_filename,
            resolution=res,
            total_modifications=len(changes),
            changes=changes,
            full_force_confirmed=full_force,
            full_force_evidence=full_force_ev,
            preserved_provisions_summary="All provisions not expressly modified by the amendment remain in full force and effect.",
            business_impact_items=impact_items,
            comparison_timestamp=str(time.time()),
        )

    def resolve_amendment_chain(self, root_doc_id: str, ordered_amendment_ids: List[str]) -> List[VersionComparisonReport]:
        """Resolve a linear multi-tier amendment chain (Master -> Amendment 1 -> Amendment 2 ...).

        Preserves chronological delta layers and layer-specific physical provenance.
        """
        reports: List[VersionComparisonReport] = []
        current_base = root_doc_id

        for amend_id in ordered_amendment_ids:
            rep = self.compare_versions(amendment_doc_id=amend_id, parent_doc_id=current_base)
            if rep:
                reports.append(rep)
                current_base = amend_id

        return reports
