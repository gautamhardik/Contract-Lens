"""Deterministic and hybrid extraction engine for ContractIntelligence.

Extracts contract facts (parties, dates, payment terms, governing law,
termination notices, amendment modifications) directly from CanonicalDocument
blocks with strict provenance preservation.
"""

import re
from datetime import datetime, timezone
from typing import List, Optional, Tuple, Dict, Any

from src.models.canonical import CanonicalDocument, CanonicalBlock, BlockType
from src.models.intelligence import (
    ExtractionMethod,
    CandidateStatus,
    ExtractedField,
    ConflictedField,
    ContractParty,
    PaymentTerms,
    TerminationNotice,
    AmendmentFact,
    ContractIntelligence,
)


from src.temporal.dates import find_dates, iso_or_none


class ContractIntelligenceExtractor:
    """Extracts structured intelligence from CanonicalDocument blocks."""

    # Date regex patterns (e.g., June 1, 2005, October 6, 2015, 31 March 2026, 2025-02-24)
    DATE_PATTERNS = [
        re.compile(r'\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})\b', re.IGNORECASE),
        re.compile(r'\b(\d{1,2})(?:st|nd|rd|th)?\s+day\s+of\s+(January|February|March|April|May|June|July|August|September|October|November|December),?\s+(\d{4})\b', re.IGNORECASE),
        re.compile(r'\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b', re.IGNORECASE),
        re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')
    ]

    # Effective date cues
    EFFECTIVE_DATE_CUES = re.compile(
        r'(effective\s+(?:as\s+of|date|as\s+at|on)\s*(?:is|:)?\s*'
        r'|(?:made|entered\s+into|executed|signed)(?:\s+and\s+(?:entered\s+into|executed|effective))?\s+(?:as\s+of|on|this)\s*(?:this)?\s*'
        r'|dated\s+(?:as\s+of)?\s*)',
        re.IGNORECASE
    )

    # Expiration / Term cues
    EXPIRATION_CUES = re.compile(
        r'(shall\s+(?:expire|terminate|continue\s+until)|expiration\s+date|term\s+shall\s+end\s+on)\s*',
        re.IGNORECASE
    )

    # Governing law cues. The jurisdiction must be capitalised: with IGNORECASE on the
    # name, "State of Delaware without regard..." was read as "Delaware without".
    GOVERNING_LAW_CUES = re.compile(
        r'(?i:governed\s+by[^\.\;]{1,80}?laws?\s+of\s+(?:the\s+)?(?:State\s+of\s+|Commonwealth\s+of\s+|Province\s+of\s+)?)'
        r'([A-Z][a-z]+(?:\s+(?:of\s+|and\s+)?[A-Z][a-z]+){0,2})'
    )

    _NUM = r'(\d{1,3}|[a-z]+(?:[\s-][a-z]+){0,3}?)\s*(?:\((\d{1,3})\))?'
    # Payment term cues: "Net 30", "net thirty (30) days", "payable within 45 days"
    NET_PAYMENT_CUES = re.compile(
        r'\bnet\s*(\d{1,3})\b|\b(?:within|payable\s+within|due\s+within|net)\s+' + _NUM + r'\s*(?:calendar\s+)?days?\b',
        re.IGNORECASE
    )

    # Termination notice cues
    # "written notice of 30 days", "at least 30 days", and "upon thirty (30) days' prior
    # written notice". Groups 1-2 hold the number in the first form, 3-4 in the second.
    TERMINATION_NOTICE_CUES = re.compile(
        r'\b(?:(?:prior\s+)?written\s+notice\s+of|at\s+least)\s+' + _NUM + r'\s*(?:calendar\s+|business\s+)?days?\b'
        r'|\b(?:upon|on|giving|with|by|provide|providing)\s+'
        + _NUM + r'\s*(?:calendar\s+|business\s+)?days?[\'\u2019]?\s*(?:\(|prior|advance|written|notice)',
        re.IGNORECASE
    )
    # "may terminate ... for convenience / without cause / for any reason"
    CONVENIENCE_CUES = re.compile(
        r'\bconvenience\b|without\s+cause|for\s+any\s+(?:or\s+no\s+)?reason|for\s+no\s+reason|with\s+or\s+without\s+cause',
        re.IGNORECASE
    )


    def extract(self, doc: CanonicalDocument) -> ContractIntelligence:
        """Runs full extraction pipeline on the canonical document."""
        clean_blocks = doc.get_all_blocks(include_noise=False)

        parties = self._extract_parties(doc, clean_blocks)
        effective_date = self._extract_effective_date(doc, clean_blocks)
        expiration_date = self._extract_expiration_date(doc, clean_blocks)
        renewal = self._extract_renewal_language(doc, clean_blocks)
        governing_law = self._extract_governing_law(doc, clean_blocks)
        payment_terms = self._extract_payment_terms(doc, clean_blocks)
        termination_notice = self._extract_termination_notice(doc, clean_blocks)
        _ct = self._classify_contract_type(doc)
        amendment_facts = self._extract_amendment_facts(
            doc, clean_blocks, (_ct.normalized_value or _ct.raw_value or "") if _ct.is_found else "")
        referenced_schedules = self._extract_referenced_schedules(clean_blocks)

        contract_type = self._classify_contract_type(doc)

        return ContractIntelligence(
            document_id=doc.document_id,
            filename=doc.filename,
            contract_type=contract_type,
            effective_date=effective_date,
            expiration_date=expiration_date,
            renewal_language=renewal,
            governing_law=governing_law,
            parties=parties,
            payment_terms=payment_terms,
            termination_notice=termination_notice,
            amendment_facts=amendment_facts,
            referenced_schedules=referenced_schedules,
            conflicts={},
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            metadata={"total_clean_blocks": len(clean_blocks)}
        )

    def _classify_contract_type(self, doc: CanonicalDocument) -> ExtractedField[str]:
        """Classifies document archetype with provenance."""
        first_page_blocks = [b for b in doc.pages[0].blocks if not b.is_sec_noise] if doc.pages else []
        combined_header = " ".join([b.normalized_text for b in first_page_blocks[:5]])

        patterns = [
            (r'AMENDMENT\s+TO\s+MASTER\s+SERVICES\s+AGREEMENT|FIRST\s+AMENDMENT|AMENDMENT\s+CW', "Amendment"),
            (r'AMENDED\s+AND\s+RESTATED\s+MASTER\s+SERVICES\s+AGREEMENT', "Amended & Restated Master Services Agreement"),
            (r'MASTER\s+SERVICES\s+AGREEMENT|MASTER\s+SERVICE\s+AGREEMENT', "Master Services Agreement"),
            (r'SUPPLY\s+AGREEMENT|MASTER\s+SUPPLY\s+AGREEMENT', "Supply Agreement"),
            (r'SOFTWARE\s+LICENSE\s+AGREEMENT', "Software License Agreement"),
            (r'NON-DISCLOSURE\s+AGREEMENT|MUTUAL\s+NONDISCLOSURE\s+AGREEMENT', "Non-Disclosure Agreement"),
            (r'DATA\s+PROCESSING\s+AGREEMENT|EXCLUSIVE\s+LICENSE\s+AGREEMENT', "Exclusive License / DPA Provisions"),
            (r'STANDARD\s+SERVICES\s+AGREEMENT', "Standard Services Agreement + SOW"),
            (r'PROCESSING\s+AGREEMENT', "Processing Agreement")
        ]

        for pat, cat in patterns:
            for b in first_page_blocks[:6]:
                if re.search(pat, b.normalized_text, re.IGNORECASE):
                    return ExtractedField[str](
                        field_name="contract_type",
                        raw_value=b.normalized_text[:80],
                        normalized_value=cat,
                        confidence=0.95,
                        extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                        evidence=b.to_evidence_ref(doc.filename),
                        is_found=True
                    )

        return ExtractedField[str].not_found("contract_type", "Archetype not detected on title blocks")

    def _extract_effective_date(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[str]:
        """Effective date: the complete date nearest an "effective / made as of / dated"
        phrase on the first two pages. When the opening says the agreement takes effect
        on its signature ("effective as of the last date ... executed", "the date indicated
        in the signature box"), only a date labelled "Effective Date:" is used: any other
        date there belongs to another agreement it refers to.

        A block can hold a whole page, so the first date anywhere in a block with a cue
        is not good enough: the date is taken right after the cue ("made as of June 21,
        1999") or right before it ("June 21, 1999 (the "Effective Date")")."""
        opening = " ".join(b.normalized_text for b in blocks if b.page_number == 1)[:4000]
        on_signature = bool(self.EFFECTIVE_ON_SIGNATURE.search(opening))
        for b in [b for b in blocks if b.page_number <= 2 and not on_signature]:
            t = b.normalized_text
            dates = find_dates(t)
            if not dates:
                continue
            for cue in self.EFFECTIVE_DATE_CUES.finditer(t):
                after = [d for d in dates if cue.end() - 2 <= d[0] <= cue.end() + 60]
                before = [d for d in dates if cue.start() - 40 <= d[1] <= cue.start() + 2]
                pick = after[0] if after else (before[-1] if before else None)
                if pick:
                    start, end, iso = pick
                    return ExtractedField[str](
                        field_name="effective_date",
                        raw_value=t[start:end],
                        normalized_value=iso,
                        confidence=0.92,
                        extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                        evidence=b.to_evidence_ref(doc.filename),
                        is_found=True
                    )

        # Later pages and other wording, clearest first: a labelled date in the signature
        # block ("Effective Date: November 30, 2006"), then "shall commence on / come into
        # force as of" about the agreement, then the date a letter agreement is headed with.
        def field(b, d, confidence):
            return ExtractedField[str](
                field_name="effective_date", raw_value=b.normalized_text[d[0]:d[1]], normalized_value=d[2],
                confidence=confidence, extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                evidence=b.to_evidence_ref(doc.filename), is_found=True)

        for cues, confidence in ((self.EFFECTIVE_LABEL, 0.9), (self.COMMENCE_CUES, 0.8)):
            if on_signature and cues is self.COMMENCE_CUES:
                break
            for b in blocks:
                t = b.normalized_text
                dates = find_dates(t)
                for cue in cues.finditer(t) if dates else ():
                    pick = next((d for d in dates if cue.end() - 1 <= d[0] <= cue.end() + 12), None)
                    if pick and (cues is self.EFFECTIVE_LABEL or re.search(
                            r"\b(?:this|the)\s+(?:\w+\s+)?(?:agreement|contract|term)\b",
                            self._sentence_around(t, cue.start()), re.I)):
                        return field(b, pick, confidence)
        first_page = [b for b in blocks if b.page_number == 1]
        if not on_signature and re.search(r"\bletter\s+agreement\b|\bDear\s", opening[:3000]):
            for b in first_page:
                dates = find_dates(b.normalized_text)
                if dates:
                    return field(b, dates[0], 0.75)
        return ExtractedField[str].not_found("effective_date")

    EFFECTIVE_ON_SIGNATURE = re.compile(
        r"\beffective\s+(?:as\s+of|on|upon)\s+(?:the\s+)?(?:last\s+)?date\s+(?:of\s+(?:the\s+)?(?:execution|last\s+signature)|(?:the\s+|this\s+)?\w+\s+is\s+executed|on\s+which)"
        r"|\beffective\s+date\s+(?:indicated|shown|set\s+forth|stated)\s+in\s+the\s+signature"
        r"|\bdate\s+of\s+(?:execution\s+by\s+)?the\s+last\s+signat", re.IGNORECASE)
    EFFECTIVE_LABEL = re.compile(r"\beffective\s+date\s*[:\-\u2013]\s*", re.IGNORECASE)
    COMMENCE_CUES = re.compile(
        r"\b(?:commenc(?:e|es|ing)|begin(?:s|ning)?|come\s+into\s+(?:force|effect)|become\s+effective|(?:be|is)\s+effective)"
        r"(?:\s+effective)?\s+(?:on|as\s+of|from)?\s*(?:the\s+)?", re.IGNORECASE)

    # "shall expire on", "shall continue until", "ending on", "through and including"
    EXPIRATION_NEAR_CUES = re.compile(
        r'\b(?:expir(?:e|es|ing|ation\s+date)|terminat(?:e|es|ing)|end(?:s|ing)?|continu(?:e|es|ing)(?:\s+in\s+(?:full\s+force\s+and\s+)?effect)?)'
        r'\s+(?:on|at|until|through|upon|as\s+of)\b'
        r'|\b(?:expiring|concluding|ending)\b',
        re.IGNORECASE
    )
    # "from February 1, 2019 through January 31, 2024": what joins the two dates.
    DATE_RANGE_JOIN = re.compile(r"^[\s,()\"\u201c\u201d]*(?:through|thru|to|until|and\s+(?:ending|concluding|expiring|continuing\s+(?:until|through)))"
                                 r"\s*(?:and\s+including\s*)?(?:on\s+)?$", re.IGNORECASE)

    def _extract_expiration_date(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[str]:
        """Calendar end date of the agreement: a complete date right after "expire on /
        continue until / ending on" in a sentence about the agreement or its term.
        Relative terms ("five years after the Effective Date") are not converted."""
        for b in blocks:
            t = b.normalized_text
            dates = find_dates(t)
            if not dates:
                continue
            for cue in self.EXPIRATION_NEAR_CUES.finditer(t):
                after = [d for d in dates if cue.end() - 1 <= d[0] <= cue.end() + 25]
                if not after:
                    continue
                sentence = self._sentence_around(t, cue.start()).lower()
                if not re.search(r"\bagreement\b|\bterm\b|\bcontract\b|\blicense\b", sentence):
                    continue
                if re.search(r"\bnotice\b|\binvoice|\bpayment", sentence):
                    continue  # a notice or payment deadline, not the end of the agreement
                if re.search(r"\b(?:contract|calendar|fiscal|lease|royalty)\s+(?:year|quarter)", sentence) or (
                        "period" in sentence and not re.search(
                            r"\b(?:the|initial)\s+term\b|\bthis\s+(?:\w+\s+)?agreement\s+(?:shall|will|is|commenc|expir|terminat)", sentence)):
                    continue  # the end of a defined period, not of the agreement
                start, end, iso = after[0]
                return ExtractedField[str](
                    field_name="expiration_date",
                    raw_value=t[start:end],
                    normalized_value=iso,
                    confidence=0.8,
                    extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                    evidence=b.to_evidence_ref(doc.filename),
                    is_found=True
                )

        # The term given as a range: "for five years from February 1, 2019 through January 31, 2024".
        for b in blocks:
            t = b.normalized_text
            dates = find_dates(t)
            for d1, d2 in zip(dates, dates[1:]):
                if d2[2] <= d1[2] or not self.DATE_RANGE_JOIN.search(t[d1[1]:d2[0]]):
                    continue
                lead = t[max(0, d1[0] - 160):d1[0]].lower()
                if not re.search(r"\bterm\b|\bthis\s+(?:\w+\s+)?agreement\s+(?:shall|will|is)\b", lead) or re.search(
                        r"\bfiscal|\bcalendar\s+year|\bquarter|\bpayment|\binvoice|\breport", lead):
                    continue
                return ExtractedField[str](
                    field_name="expiration_date", raw_value=t[d2[0]:d2[1]], normalized_value=d2[2], confidence=0.75,
                    extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                    evidence=b.to_evidence_ref(doc.filename), is_found=True)

        return ExtractedField[str].not_found("expiration_date", "No fixed calendar expiration date identified")

    # Renewal clauses ("shall automatically renew for successive one-year terms") come
    # first; a mere mention ("any renewal term", a "Renewal Term" definition) is used
    # only when a contract has no such clause. Same phrases as before, so whether
    # renewal is found does not change; only which block is cited does.
    _RENEWAL_STRONG = ("automatically renew", "automatic renewal", "successive terms", "consecutive terms")
    _RENEWAL_WEAK = ("renewal term",)
    # The same thing in other words. Automatic: it goes on unless someone acts.
    _RENEWAL_AUTO = re.compile(
        r"\bautomatically\s+(?:be\s+)?(?:\w+\s+)?(?:renew\w*|extend\w*|continue\w*|prolong\w*)"
        r"|\b(?:renew|extend|continue|prolong)(?:ed|s)?\s+automatically"
        r"|\bautomatic\s+(?:renewal|extension)"
        r"|\b(?:renew\w*|extend\w*|continue\w*)\s+(?:\w+\s+){0,6}?(?:for\s+)?(?:successive|consecutive)\b"
        r"|\bcontinue\w*\s+(?:in\s+(?:full\s+)?(?:force|effect)[\w\s]{0,20}?\s)?(?:on\s+a\s+)?(?:month|year)[\s-]+(?:to|by)[\s-]+(?:month|year)\b"
        r"|\beffective\s+month\s+to\s+month\b"
        r"|\bthereafter\s+(?:until|unless)\s+(?:\w+\s+)?terminated\b", re.IGNORECASE)
    # Optional: it goes on only if a party (or both) chooses to.
    _RENEWAL_OPTION = re.compile(
        r"\b(?:option|right)\s+(?:to|of)\s+(?:renew|extend)(?:ing)?\s+(?:this|the)\s+(?:\w+\s+)?(?:agreement|contract|term)"
        r"|\bmay\s+(?:be\s+)?(?:renew|extend)(?:ed)?\s+(?:this\s+agreement|the\s+(?:initial\s+)?term|for\s+(?:an?\s+)?(?:additional|further|successive))"
        r"|\bagreement\s+(?:may|can)\s+be\s+(?:renewed|extended)\b"
        r"|\bis\s+renewable\s+for\b|\bextend(?:able|ible)\s+for\b", re.IGNORECASE)

    def _extract_renewal_language(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[str]:
        """Extracts renewal conditions or automatic extension clauses. raw_value is the
        sentence that contains the renewal wording (it was the block's first 120
        characters, which often did not contain it)."""
        # Phrase by phrase, clearest first, so "will automatically renew" in the term
        # clause wins over "successive terms" in a side mention earlier in the text.
        mention: Optional[ExtractedField[str]] = None
        for keys in (self._RENEWAL_STRONG, self._RENEWAL_AUTO, self._RENEWAL_OPTION, self._RENEWAL_WEAK):
            if not isinstance(keys, tuple):
                for b in blocks:
                    for m in keys.finditer(b.normalized_text):
                        sentence = self._clause_sentence(b.normalized_text, m.start())
                        if not re.search(r"\bagreement\b|\bterm\b|\bcontract\b", sentence, re.I):
                            continue
                        # "in effect thereafter until terminated" with no first term is an
                        # open-ended contract, not a renewal.
                        if m.group(0).lower().startswith("thereafter") and not re.search(
                                r"\binitial\b|\b(?:year|month)s?\b", sentence, re.I):
                            continue
                        auto = keys is self._RENEWAL_AUTO
                        return ExtractedField[str](
                            field_name="renewal_language", raw_value=sentence,
                            normalized_value=("Automatic / Successive Renewal Detected" if auto
                                              else "Renewal by option or agreement (not automatic)"),
                            confidence=0.85 if auto else 0.8,
                            extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                            evidence=b.to_evidence_ref(doc.filename), is_found=True)
                continue
            for b, hit in ((b, k) for k in keys for b in blocks if k in b.normalized_text.lower()):
                low = b.normalized_text.lower()
                sentence = self._clause_sentence(b.normalized_text, low.index(hit))
                # A mention alone ("any Renewal Term", a definition) does not show that
                # renewal is automatic (an extension may need both parties), unless its
                # sentence says so ("shall be extended for successive one-year terms").
                automatic = keys is self._RENEWAL_STRONG or bool(
                    re.search(r"\b(automatic\w*|successive|consecutive|evergreen)\b", sentence, re.I))
                return ExtractedField[str](
                    field_name="renewal_language",
                    raw_value=sentence,
                    normalized_value=("Automatic / Successive Renewal Detected" if automatic
                                      else "Renewal term mentioned (automatic renewal not shown)"),
                    confidence=0.90 if automatic else 0.6,
                    extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                    evidence=b.to_evidence_ref(doc.filename),
                    is_found=True
                )

        return mention or ExtractedField[str].not_found("renewal_language")

    @staticmethod
    def _clause_sentence(text: str, pos: int, limit: int = 300) -> str:
        """The sentence of `text` containing position `pos` (at most `limit` chars)."""
        starts = [m.end() for m in re.finditer(r"[.;]\s", text[:pos])]
        start = starts[-1] if starts else max(0, pos - limit // 2)
        end_m = re.search(r"[.;](?:\s|$)", text[pos:])
        end = pos + end_m.end() if end_m else len(text)
        if end - start > limit:  # long sentence: keep the part around the match
            start = max(start, min(pos - limit // 3, end - limit))
            end = min(end, start + limit)
        return " ".join(text[start:end].split())

    # "governed by / construed in accordance with / interpreted under ... the laws of"
    GOVERNING_LAW_LEAD = re.compile(
        r'\b(?:governed|construed|interpreted|enforced|determined|performed|controlled)\b[^.;]{0,120}?\blaws?\s+(?:and\s+(?:judicial\s+)?decisions\s+)?'
        r'(?:of\s+(?:the\s+)?|(?=(?:State|Commonwealth|Province)\s+of\b))',  # "the internal laws State of ..."
        re.IGNORECASE
    )
    # "The laws of the State of Texas shall govern this Agreement"
    GOVERNING_LAW_SUBJECT = re.compile(r'\blaws?\s+of\s+(?:the\s+)?', re.IGNORECASE)
    # "governed by New York law"
    GOVERNING_LAW_NAME_FIRST = re.compile(
        r'\b(?:governed|construed|interpreted)\b[^.;]{0,60}?\b(?:by|under|with)\s+(?:the\s+)?(?:(?:internal|substantive)\s+)?',
        re.IGNORECASE
    )
    _US_STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|"
                  "Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|"
                  "Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|"
                  "New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|"
                  "South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|"
                  "Wisconsin|Wyoming|District of Columbia")
    _OTHER_JURISDICTIONS = ("England and Wales|England|Scotland|Ireland|Ontario|British Columbia|Alberta|Quebec|"
                            "Canada|Hong Kong|Singapore|Israel|Germany|Switzerland|the Netherlands|Netherlands|"
                            "France|Japan|India|Australia|New South Wales|Victoria|Sweden|Norway|Denmark|"
                            "People's Republic of China|PRC|China|Taiwan|Korea|Cayman Islands|Bermuda|Luxembourg")
    KNOWN_JURISDICTION = re.compile(
        r'(?:State\s+of\s+|Commonwealth\s+of\s+|Province\s+of\s+)?\b(English(?=\s+laws?\b)|' + _US_STATES.replace(" ", r"\s+") + "|"
        + _OTHER_JURISDICTIONS.replace(" ", r"\s+") + r')\b',
        re.IGNORECASE
    )

    def _extract_governing_law(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[str]:
        """Governing law: the jurisdiction named right after "governed by / construed in
        accordance with ... the laws of". Known jurisdictions are matched in any case
        (all-caps clauses are common); other names must be capitalised."""
        for i in range(len(blocks) - 1, -1, -1):  # the clause usually sits near the end
            b = blocks[i]
            t = b.normalized_text
            # Layout analysis can split one sentence over two blocks ("...construed in
            # accordance with the laws" | "of the state of California ..."): read the
            # start of the next block too.
            if i + 1 < len(blocks):
                t = t + " " + blocks[i + 1].normalized_text[:200]
            if not re.search(r"\blaws?\b", t, re.IGNORECASE):
                continue
            for lead in self.GOVERNING_LAW_LEAD.finditer(t):
                tail = t[lead.end():lead.end() + 70]
                known = self.KNOWN_JURISDICTION.match(tail)
                if known:
                    name = " ".join(known.group(1).split())
                    state = self._canonical_jurisdiction(name)
                else:
                    m = self.GOVERNING_LAW_CUES.search(t[lead.start():lead.end() + 70])
                    state = m.group(1).strip() if m else ""
                    if state.lower() in ("", "this", "such", "the", "any", "which", "united", "applicable"):
                        continue
                return ExtractedField[str](
                    field_name="governing_law",
                    raw_value=t[lead.start():lead.end() + len(tail.split(",")[0])][:200],
                    normalized_value=state,
                    confidence=0.88,
                    extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                    evidence=b.to_evidence_ref(doc.filename),
                    is_found=True
                )

            for lead, after in [(m, r"(?:\s+State)?\s+laws?\b") for m in self.GOVERNING_LAW_NAME_FIRST.finditer(t)] + \
                    [(m, r",?\s+(?:shall|will|must)?\s*(?:govern|control|apply\s+to\s+this)") for m in self.GOVERNING_LAW_SUBJECT.finditer(t)]:
                known = self.KNOWN_JURISDICTION.match(t, lead.end())
                if known and re.match(after, t[known.end():], re.IGNORECASE):
                    return ExtractedField[str](
                        field_name="governing_law",
                        raw_value=t[lead.start():known.end() + 5][:200],
                        normalized_value=self._canonical_jurisdiction(" ".join(known.group(1).split())),
                        confidence=0.88,
                        extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                        evidence=b.to_evidence_ref(doc.filename),
                        is_found=True
                    )

        return ExtractedField[str].not_found("governing_law")

    def _canonical_jurisdiction(self, name: str) -> str:
        """"NEW YORK" -> "New York", "england and wales" -> "England and Wales"."""
        if name.lower() == "english":
            return "England"
        for option in (self._US_STATES + "|" + self._OTHER_JURISDICTIONS).split("|"):
            if option.lower() == name.lower():
                return option
        return name.title()

    _NOT_A_PAYMENT_TERM = re.compile(
        r"\brefund|\brepa(?:y|id)|\bfails?\s+to\s+(?:cure|pay|remedy)|\bcure\s+such|\bnot\s+(?:been\s+)?(?:received|invoiced)|"
        r"\bshall\s+not\s+invoice|\bdisput(?:e|es|ing)\b[^.;]{0,80}\b(?:notif|within)|\bone-?time\s+(?:payment|fee)|"
        r"\bin\s+breach\b|\bhas\s+breached\b|\bwithholding\b|\bnot\s+delivered\b", re.IGNORECASE)
    _PAYMENT_DUTY = re.compile(
        r"\bnet\s*\(?\w+|\b(?:is|are|be|become|becomes|and)\s+(?:due|payable|paid)\b|\bdue\s+(?:and\s+payable\s+)?(?:with)?in\b|"
        r"\b(?:shall|will|must|agrees\s+to|to)\s+(?:\w+\s+)?(?:pay|remit)\b|\bpayable\b|\bpayments?\s+(?:terms?|for|of|shall|will|is|are)\b",
        re.IGNORECASE)

    def _extract_payment_terms(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[PaymentTerms]:
        """Extracts payment term days (e.g. Net 30, within 30 days of receipt of invoice)."""
        for b in blocks:
            low = b.normalized_text.lower()
            if not re.search(r"\binvoice|\bpayable\b|\bpayment|\bnet\s*\d", low):
                continue
            for m in self.NET_PAYMENT_CUES.finditer(b.normalized_text):
                # The sentence holding the period must be about paying, not about curing a
                # breach or giving notice ("within 30 days" also appears there).
                sentence = self._sentence_around(b.normalized_text, m.start()).lower()
                if not re.search(r"\binvoice|\bpay|\bnet\s*\d|\bremit", sentence):
                    continue
                if re.search(r"\bcure|\bbreach|terminat|\bnotice\b", sentence) and "invoice" not in sentence:
                    continue
                # Other deadlines that mention money: a refund, a cure period, the time to
                # send or dispute an invoice, what follows if an advance is not received.
                if self._NOT_A_PAYMENT_TERM.search(sentence) or not self._PAYMENT_DUTY.search(sentence):
                    continue
                num_days = int(m.group(1)) if m.group(1) else self._parse_num_days(m.group(3) or m.group(2) or "")
                if num_days:
                    payment_obj = PaymentTerms(
                        payment_type=f"Net {num_days}",
                        payment_days=num_days,
                        raw_text=m.group(0),
                        evidence=b.to_evidence_ref(doc.filename)
                    )
                    return ExtractedField[PaymentTerms](
                        field_name="payment_terms",
                        raw_value=m.group(0),
                        normalized_value=payment_obj,
                        confidence=0.90,
                        extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                        evidence=b.to_evidence_ref(doc.filename),
                        is_found=True
                    )

        return ExtractedField[PaymentTerms].not_found("payment_terms")

    @staticmethod
    def _sentence_around(text: str, pos: int) -> str:
        start = max(text.rfind(". ", 0, pos), text.rfind("; ", 0, pos))
        end_candidates = [i for i in (text.find(". ", pos), text.find("; ", pos)) if i != -1]
        end = min(end_candidates) if end_candidates else len(text)
        return text[start + 1 if start != -1 else 0:end + 1]

    def _extract_termination_notice(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> ExtractedField[TerminationNotice]:
        """Termination notice period in days. A termination-for-convenience clause wins
        over other notice periods (cure periods, breach notices) when the contract has one."""
        at_will = self._find_at_will_termination(doc, blocks)
        first: Optional[ExtractedField[TerminationNotice]] = None
        for b in blocks:
            low = b.normalized_text.lower()
            if "terminat" not in low:
                continue
            for m in self.TERMINATION_NOTICE_CUES.finditer(b.normalized_text):
                num_days = self._parse_num_days(next((g for g in (m.group(2), m.group(1), m.group(4), m.group(3)) if g), ""))
                if not num_days:
                    continue
                sentence = self._sentence_around(b.normalized_text, m.start())
                if "terminat" not in sentence.lower():
                    continue
                convenience = bool(self.CONVENIENCE_CUES.search(sentence)) and not self._TRIGGERED.search(sentence)
                notice_obj = TerminationNotice(
                    notice_days=num_days,
                    termination_type="Convenience" if convenience else "Standard / Breach",
                    raw_text=m.group(0),
                    evidence=b.to_evidence_ref(doc.filename)
                )
                field = ExtractedField[TerminationNotice](
                    field_name="termination_notice",
                    raw_value=m.group(0),
                    normalized_value=notice_obj,
                    confidence=0.88,
                    extraction_method=ExtractionMethod.DETERMINISTIC_REGEX,
                    evidence=b.to_evidence_ref(doc.filename),
                    is_found=True
                )
                if convenience:
                    return field
                first = first or field
        return at_will or first or ExtractedField[TerminationNotice].not_found("termination_notice")

    # Who may end it: "either party may terminate", "may be terminated by", "has the right to terminate"
    _MAY_TERMINATE = re.compile(
        r"\b(?:may,?|can|shall\s+have\s+the\s+(?:right|option|ability)\s+to|(?:has|have|reserves?)\s+the\s+(?:right|option)\s+to|"
        r"will\s+have\s+the\s+(?:right|ability|option)\s+to|entitled\s+to)\s+(?:[\w,']+\s+){0,14}?terminat(?:e|ed)\b"
        r"|\bterminable\s+by\b|\buntil\s+terminated\s+by\s+(?:either|any)\b", re.IGNORECASE)
    _WHOLE_AGREEMENT = re.compile(
        r"\bterminat(?:e|ed)\s+(?:\w+\s+){0,3}?(?:this|the|your)\s+(?:\S+\s+){0,3}?(?:agreement|contract|engagement|employment|term)\b"
        r"|\b(?:this|the)\s+(?:\w+\s+){0,3}?(?:agreement|contract|engagement)\s+(?:\w+\s+){0,4}?(?:be\s+)?terminat(?:ed|able)\b"
        r"|\bagreement\s+shall\s+be\s+terminable\b|\buntil\s+terminated\s+by\s+either\b", re.IGNORECASE)
    # A reason is needed: then it is not termination at will.
    _NEEDS_A_REASON = re.compile(
        r"\bbreach|\bdefault|\bfail(?:s|ed|ure)?\b|\binsolven|\bbankrupt|\bin\s+the\s+event\b|\bupon\s+the\s+occurrence|\bcured?\b|"
        r"\b(?:for|with)\s+(?:good\s+)?cause\b|\bchange\s+(?:of|in)\s+control|\bforce\s+majeure|\bviolat|\bif\b|\bwhere\b|\bnon-?payment|"
        r"\bbecause\b|\bin\s+case\b|\bwhen\s+(?:one|any)\b|\bfrom\s+and\s+after\b|\bas\s+a\s+result\b|\bmutual(?:ly)?\b|\bfollowing\s+(?:a|an|any)\b|\bnot\s+(?:be\s+)?terminat", re.IGNORECASE)
    # Even next to "for any reason" or "without cause", these show a trigger event is needed.
    _TRIGGERED = re.compile(
        r"\bby\s+(?:mutual\s+|written\s+)*(?:agreement|consent)\b|\bif\s+(?:the\s+)?\w+\s+(?:\w+,?\s+){0,3}?fails?\b|^\W*(?:\(\w\)\s*)?should\s|"
        r"\bin\s+the\s+event\b|\bif\s+(?:the\s+other|either|any|such)\b|\bfor\s+cause\s+if\b|\bbecomes?\s+(?:bankrupt|insolvent)|"
        r"\bupon\s+the\s+occurrence\b|\bwhen\s+(?:one|any)\s+of\b", re.IGNORECASE)
    _FREELY = re.compile(r"\bat\s+any\s+time\b|\bsole\s+discretion\b|\bnotice\b|\bnotification\b", re.IGNORECASE)

    def _find_at_will_termination(self, doc, blocks) -> Optional[ExtractedField[TerminationNotice]]:
        """The clause that lets a party end the agreement without a reason, however it is
        worded: "for convenience", or simply "either party may terminate this Agreement
        upon sixty (60) days' notice" with no condition. The period may be stated in
        months, redacted or absent; notice_days is then None and the clause is kept."""
        best = None
        for b in blocks:
            t = b.normalized_text
            if "terminat" not in t.lower() and "terminable" not in t.lower():
                continue
            for m in self._MAY_TERMINATE.finditer(t):
                start = max((x.end() for x in re.finditer(r"[.;]\s", t[:m.start()])), default=0)
                end_m = re.search(r"[.;](?:\s|$)", t[m.end():])
                sentence = t[start:m.end() + (end_m.end() if end_m else len(t))][:700]
                explicit = bool(self.CONVENIENCE_CUES.search(sentence))
                if not self._WHOLE_AGREEMENT.search(sentence):
                    continue
                if explicit and self._TRIGGERED.search(sentence):
                    continue
                if not explicit and (self._TRIGGERED.search(sentence) or self._NEEDS_A_REASON.search(sentence) or not self._FREELY.search(sentence)):
                    continue
                n = next((self._parse_num_days(next((g for g in (x.group(2), x.group(1), x.group(4), x.group(3)) if g), ""))
                          for x in self.TERMINATION_NOTICE_CUES.finditer(sentence)), None)
                score = (explicit, n is not None)
                if best is None or score > best[0]:
                    best = (score, b, " ".join(sentence.split()), n)
        if best is None:
            return None
        _, b, sentence, n = best
        ref = b.to_evidence_ref(doc.filename)
        return ExtractedField[TerminationNotice](
            field_name="termination_notice", raw_value=sentence[:300],
            normalized_value=TerminationNotice(notice_days=n or None, termination_type="Convenience",
                                               raw_text=sentence[:300], evidence=ref),
            confidence=0.85, extraction_method=ExtractionMethod.DETERMINISTIC_REGEX, evidence=ref, is_found=True)

    # "between Acme Labs Inc., a Delaware corporation (...)", "2. BETA LIMITED, a company
    # incorporated in ...", "Licensee Name: Gamma (Pty) Ltd (“Licensee”)"
    _PARTY_WORD = r"[A-Z0-9][\w*.&'\u2019/\-]*|\((?:Pty|PTY|UK|US|No\.)\)?[^)]{0,6}\)"
    _PARTY_INTRO = re.compile(
        r"(?:\b(?:[Bb]etween|BETWEEN|[Aa]mong|AMONG|[Aa]nd|AND|[Bb]y|BY)\b[:\s]*|\b(?:Licensor|Licensee|Supplier|Customer|Buyer|Seller|Vendor|Client)(?:\s+Name)?:\s*|[;.\-]\s+)"
        r"(?:\(?\d{1,2}[.)]\s*|\([a-z]\)\s*)?"
        r"(?P<name>(?:" + _PARTY_WORD + r")(?:,?\s+(?:" + _PARTY_WORD + r"|of|and|&)){0,9}?),?\s*"
        r"(?=(?:\([A-Z][^()\u201c\"]{1,40}\),?\s*)?[Aa]n?\s+(?:[\w\-]+\s+){0,7}?(?:corporation|company|partnership|association|bank|trust|entity|Corporation|Company)\b"
        r"|an?\s+[A-Z][a-z]+,\s|\((?:formerly|previously|f/k/a)\b|[\(\u201c\"]\s*(?:the\s+|hereinafter\s+)?[\u201c\"])")

    def _parties_from_opening(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> List[ContractParty]:
        """Parties introduced with what they are ("a Delaware corporation") or their short
        name in quotes, in the opening of the agreement."""
        head = [b for b in blocks if b.page_number <= 2]
        text, spans = "", []
        for b in head:
            spans.append((len(text), b))
            text += b.normalized_text + " "
        start = re.search(r"\bby\s+and\s+(?:between|among)\b(?!\s+CUSTOMER)|\bbetween\s*:|\bbetween\b|\bamong\b|\bLicensor:", text, re.I)
        if not start:
            return []
        stop = re.search(r"\bWHEREAS\b|\bRECITALS\b|\bWITNESSETH\b|\bBackground\b", text[start.end():])
        end = min(start.end() + 3000, start.end() + stop.start() if stop else len(text))
        out: List[ContractParty] = []
        for m in self._PARTY_INTRO.finditer(text, start.start(), end):
            name = re.sub(r"^(?:(?:and|AND|&|\d{1,2}\.)\s+)+", "", m.group("name"))
            name = re.sub(r",\s*\d.*$", "", name).strip(" ,;")  # an address after the name
            if name[:1].isdigit() or re.search(r"\b(?:TERMS|REV|Road|Street|Avenue)\b", name):
                continue
            if len(re.sub(r"[^A-Za-z]", "", name)) < 3 or re.match(
                    r"(?i)^(?:this|the|agreement|effective|each|section|exhibit|party|parties|customer|supplier|provider|company|whereas)\b", name):
                continue
            if name.lower() in (p.name.lower() for p in out):
                continue
            block = [b for pos, b in spans if pos <= m.start("name")][-1]
            out.append(ContractParty(name=name[:120], raw_text=m.group(0).strip()[:100], evidence=block.to_evidence_ref(doc.filename)))
            if len(out) >= 6:
                break
        return out

    def _extract_parties(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> List[ContractParty]:
        """Contracting parties. The opening's own introductions come first; the older
        patterns (cover page, company suffixes) are used when it names fewer than two."""
        opening = self._parties_from_opening(doc, blocks)
        if len(opening) >= 2:
            return opening
        found = self._parties_by_suffix(doc, blocks)
        known = {re.sub(r"[^a-z0-9]", "", p.name.lower()) for p in found}
        return found + [p for p in opening if not any(
            re.sub(r"[^a-z0-9]", "", p.name.lower())[:12] in k or k in re.sub(r"[^a-z0-9]", "", p.name.lower()) for k in known)]

    def _parties_by_suffix(self, doc: CanonicalDocument, blocks: List[CanonicalBlock]) -> List[ContractParty]:
        parties: List[ContractParty] = []
        preamble_blocks = [b for b in blocks if b.page_number <= 2]

        corp_suffix = r'(?:Inc|LLC|Corp|Corporation|Co|Ltd|Pty\s+Ltd|L\.P\.|N\.A\.)(?:\b|\.)'
        noise_prefix = re.compile(r'^(?:(?:is\s+)?entered\s+into\s+)?(?:by\s+and\s+between|between|by\s+and\s+among|and|,)\s+', re.IGNORECASE)

        # Cover-page layout: the title page lists the parties on separate lines
        #   BY AND BETWEEN / <party> / AND / <party>
        # which the sentence patterns below never see.
        for i, b in enumerate(preamble_blocks[:-3]):
            if b.normalized_text.strip().lower() not in ("by and between", "between", "by and among"):
                continue
            first, joiner, second = preamble_blocks[i + 1:i + 4]
            if joiner.normalized_text.strip().lower() != "and":
                continue
            for pb in (first, second):
                name = pb.normalized_text.strip().rstrip(",")
                if 3 < len(name) <= 90 and name.lower() not in ("and", "recitals"):
                    parties.append(ContractParty(name=name, raw_text=name[:100], evidence=pb.to_evidence_ref(doc.filename)))
            if len(parties) >= 2:
                return parties
            parties = []

        for b in preamble_blocks:
            t = b.normalized_text
            # Skip confidential treatment legends or SEC filing notices
            if "confidential treatment" in t.lower() or "securities and exchange commission" in t.lower():
                continue

            # Only inspect blocks that exhibit contract preamble characteristics
            if not any(cue in t.lower() for cue in ["entered into", "by and between", "by and among", "made as of", "agreement", "amendment"]):
                continue

            # Try corporate designation pattern first
            # Find each company suffix, then read the words before it. (One pattern for
            # "words + suffix" retried from every word: 24,000 characters took 29 s.)
            cand_matches, done = [], 0
            for sm in re.finditer(rf"(?:,\s*|\s+){corp_suffix}", t, re.IGNORECASE):
                lead = re.search(r"[A-Za-z0-9*.'\-]+(?:\s+[A-Za-z0-9*.'\-]+)*$", t[max(done, sm.start() - 200):sm.start()])
                if lead:
                    cand_matches.append(lead.group(0) + sm.group(0))
                    done = sm.end()
            found_names = []
            for raw_cand in cand_matches:
                # Keep only the name: drop a leading sentence up to "by and between", stray
                # punctuation from the previous name, and a leading "and".
                cand = re.sub(r"^[.,;:\s]+", "", raw_cand)
                cand = re.sub(r"(?is)^.*\b(?:by\s+and\s+between|by\s+and\s+among|between|among)\s+", "", cand)
                cand = re.sub(r"(?i)^and\s+", "", cand)
                cand = noise_prefix.sub('', cand).strip()
                if cand.lower().startswith(('a delaware', 'a texas', 'a california', 'a new york', 'the ', 'each a ', 'either a ')):
                    continue
                clean = self._clean_party_name(cand)
                if clean and clean not in found_names and len(clean) > 3:
                    found_names.append(clean)
                    parties.append(ContractParty(
                        name=clean,
                        raw_text=raw_cand[:100],
                        evidence=b.to_evidence_ref(doc.filename)
                    ))

            if len(parties) >= 2:
                break

            # Fallback to standard between X and Y
            if not parties:
                m = re.search(r'(?:by\s+and\s+between|between|by\s+and\s+among)\s+([A-Z0-9\.,\s\(\)\'\-]+?)\s+(?:and|,)\s+([A-Z0-9\.,\s\(\)\'\-]+?)(?:\s*\(|\s+RECITALS|\s+WHEREAS|\.$)', t)
                if m:
                    p1_raw = m.group(1).strip()
                    p2_raw = m.group(2).strip()
                    p1_clean = self._clean_party_name(p1_raw)
                    p2_clean = self._clean_party_name(p2_raw)

                    if p1_clean:
                        parties.append(ContractParty(
                            name=p1_clean,
                            raw_text=p1_raw[:100],
                            evidence=b.to_evidence_ref(doc.filename)
                        ))
                    if p2_clean:
                        parties.append(ContractParty(
                            name=p2_clean,
                            raw_text=p2_raw[:100],
                            evidence=b.to_evidence_ref(doc.filename)
                        ))
                    break

        return parties

    _SECTION_REF = r'((?:Section|Article|Paragraph|Clause)\s+[0-9A-Z][0-9A-Za-z\.]*(?:\s*\([a-z0-9]+\))?)'
    _OF_AGREEMENT = r'(?:\s+of\s+(?:the|that\s+certain)\s+(?:[\w&\-]+\s+){0,5}?Agreement)?'
    AMEND_REPLACE = re.compile(
        _SECTION_REF + _OF_AGREEMENT + r'\s*,?\s+(?:is|are|shall\s+be)\s+(?:hereby\s+)?'
        r'(?:deleted\s+in\s+(?:its|their)\s+entirety\s+and\s+(?:the\s+following\s+shall\s+be\s+inserted|replaced)'
        r'|deleted\s+and\s+replaced|amended\s+and\s+restated|amended\s+to\s+read|replaced)',
        re.IGNORECASE)
    AMEND_ADD = re.compile(
        _SECTION_REF + _OF_AGREEMENT + r'\s*,?\s+(?:is|shall\s+be)\s+(?:hereby\s+)?amended\s+by\s+(?:adding|inserting)',
        re.IGNORECASE)

    def _extract_amendment_facts(self, doc: CanonicalDocument, blocks: List[CanonicalBlock],
                                 contract_type: str = "") -> List[AmendmentFact]:
        """Extracts declared modifications, only for documents that are amendments.

        "remain in full force and effect" also appears in ordinary severability clauses,
        so it is read as an amendment confirmation only inside an amendment.
        """
        from src.catalog.doc_resolver import is_amendment_document
        if not is_amendment_document(doc.filename, contract_type):
            return []
        facts: List[AmendmentFact] = []
        confirmed = False
        for b in blocks:
            t = b.normalized_text
            for m in self.AMEND_REPLACE.finditer(t):
                sec = m.group(1)
                facts.append(AmendmentFact(
                    action="DELETE_AND_REPLACE",
                    target_section=sec,
                    summary=f"Replaces {sec}.",
                    raw_text=t[:240],
                    evidence=b.to_evidence_ref(doc.filename)
                ))
            for m in self.AMEND_ADD.finditer(t):
                sec = m.group(1)
                facts.append(AmendmentFact(
                    action="ADD_COVERAGE",
                    target_section=sec,
                    summary=f"Adds new text to {sec}.",
                    raw_text=t[:240],
                    evidence=b.to_evidence_ref(doc.filename)
                ))
            if not confirmed and re.search(r'remain\s+(?:unchanged\s+and\s+)?in\s+full\s+force\s+and\s+effect', t, re.IGNORECASE):
                confirmed = True
                facts.append(AmendmentFact(
                    action="CONFIRM_FULL_FORCE",
                    target_section="General",
                    summary="Confirms unamended provisions of base agreement remain in full force and effect.",
                    raw_text=t[:240],
                    evidence=b.to_evidence_ref(doc.filename)
                ))

        return facts

    def _extract_referenced_schedules(self, blocks: List[CanonicalBlock]) -> List[str]:
        """Collects referenced schedules, exhibits, and appendices."""
        schedules = set()
        pat = re.compile(r'\b(Exhibit\s+[A-Z0-9\.]+|Schedule\s+[A-Z0-9\.]+|Appendix\s+[A-Z0-9\.]+)\b', re.IGNORECASE)
        for b in blocks:
            for match in pat.findall(b.normalized_text):
                schedules.add(match.title())
        return sorted(list(schedules))[:10]  # Top 10

    def _clean_party_name(self, raw: str) -> Optional[str]:
        """Cleans and isolates corporate entity names; returns None for fragments that are not names."""
        clean = raw.strip()
        clean = re.sub(r"^(?:\d{1,2}\.\s+|\d{4}\s+by\s+|[.,;:]\s*)+", "", clean).strip()  # list numbers, "2022 by", stray punctuation
        owner = re.search(r"(?i)\b(?:subsidiary|affiliate|division)\s+of\s+(.+)$", clean)
        if owner:  # "a wholly-owned subsidiary of ACCESS Co., Ltd" names ACCESS Co., Ltd
            clean = owner.group(1).strip()
        # Descriptions and sentence fragments, not names: "a Florida corporation",
        # "previously known as ...", "to the Chief Compliance Officer of ...".
        if re.match(r"(?i)^(?:an?|the|to|of|each|either|previously|formerly|hereinafter|its|and|or)\b", clean):
            return None
        if len(re.sub(r"(?i)\b(?:inc|llc|ltd|corp|corporation|co|limited|pty)\b|[^A-Za-z0-9]", "", clean)) < 3:
            return None  # only a corporate suffix is left, e.g. ". Ltd"
        # Cut off after corporate suffixes
        m = re.search(r'(.*?,\s*(?:Inc\.|LLC|Corp\.|Corporation|Co\.|Ltd\.|Pty\s+Ltd|L\.P\.|N\.A\.))', clean, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        if len(clean) < 60 and not clean.startswith("this"):
            return clean
        return None

    def _parse_num_days(self, val_str: str) -> Optional[int]:
        """Normalizes day representations into integer."""
        from src.temporal.engine import words_to_int
        n = words_to_int(val_str or "")
        return n if n and n <= 999 else None
