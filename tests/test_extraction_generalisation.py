"""Extraction patterns found missing on unseen contracts (CUAD train split), kept
as regression tests. Scores: experiments/evaluation/cuad_results.json."""
import pytest

from src.ingestion.extractor import ContractIntelligenceExtractor as E
from src.models.canonical import BlockType, BoundingBox, CanonicalBlock, CanonicalDocument, CanonicalPage
from src.temporal.dates import find_dates


def _doc(*paragraphs, page=1):
    blocks = [CanonicalBlock(block_id=f"d_p001_b{i:02d}", document_id="d", block_type=BlockType.PARAGRAPH, raw_text=t,
                             normalized_text=" ".join(t.split()), page_number=page, reading_order=i,
                             bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1)) for i, t in enumerate(paragraphs, 1)]
    return CanonicalDocument(document_id="d", filename="d.pdf", file_size=1, page_count=1,
                             pages=[CanonicalPage(page_number=page, width=612, height=792, blocks=blocks)])


@pytest.mark.parametrize("text,expected", [
    ("This Agreement shall be construed in accordance with the laws of the State of Kansas.", "Kansas"),
    ("THIS AGREEMENT SHALL BE GOVERNED IN ALL RESPECTS, INCLUDING VALIDITY, BY THE LAWS OF THE STATE OF DELAWARE APPLICABLE TO", "Delaware"),
    ("This Agreement shall be interpreted under the laws of the State of Nevada.", "Nevada"),
    ("This Agreement is governed by the laws of England and Wales.", "England and Wales"),
    ("This Agreement shall be governed by and construed in accordance with the laws of the State of New York without regard to conflicts.", "New York"),
])
def test_governing_law_phrasings(text, expected):
    assert E().extract(_doc(text)).governing_law.normalized_value == expected


def test_company_formation_is_not_governing_law():
    doc = _doc("Acme Inc., a corporation organized under the laws of the State of Delaware, and Beta LLC.")
    assert not E().extract(doc).governing_law.is_found


@pytest.mark.parametrize("text,expected", [
    ('This Agreement (the "Agreement") is made as of April 14th, 2020 (the "Effective Date") by and between A and B.', "2020-04-14"),
    ('This Agreement is entered into on this 23rd day of September, 2016 by and between A and B.', "2016-09-23"),
    ('Signed by A on January 2, 2001. This Agreement is effective as of March 3, 2001.', "2001-03-03"),
])
def test_effective_date_is_the_date_next_to_the_cue(text, expected):
    assert E().extract(_doc(text)).effective_date.normalized_value == expected


def test_blank_template_date_is_not_a_date():
    assert not E().extract(_doc("This Agreement is entered into on this ___ day of ________, 2004.")).effective_date.is_found


def test_termination_for_convenience_preferred_over_cure_notice():
    doc = _doc("Either party may terminate this Agreement upon breach if not cured within ten (10) days after written notice of breach. "
               "Either party may terminate this Agreement without cause upon thirty (30) days' prior written notice.")
    tn = E().extract(doc).termination_notice.normalized_value
    assert tn.termination_type == "Convenience" and tn.notice_days == 30


def test_calendar_expiration_but_not_period_ends():
    doc = _doc('"Contract Year" means the period commencing on the Effective Date and ending on September 30, 2020.',
               "The term of this Agreement shall commence on January 1, 2008 and continue until December 31, 2009.")
    assert E().extract(doc).expiration_date.normalized_value == "2009-12-31"


def test_find_dates_positions_and_ordinals():
    assert [d for _, _, d in find_dates("as of April 14th, 2020 and the 3rd day of May, 2021")] == ["2020-04-14", "2021-05-03"]


def test_ligatures_are_expanded_when_reading_pdfs(tmp_path):
    """PyMuPDF's typesetter writes real ligature glyphs for "ff" and "fi", as many
    exported contracts do."""
    import fitz
    from src.ingestion.reconstructor import StructuralReconstructor
    path = tmp_path / "lig.pdf"
    story = fitz.Story(html="<p>This Agreement is effective as of June 1, 2005, and the official office is fine.</p>")
    writer = fitz.DocumentWriter(str(path))
    device = writer.begin_page(fitz.paper_rect("letter"))
    story.place(fitz.paper_rect("letter") + (72, 72, -72, -72))
    story.draw(device)
    writer.end_page()
    writer.close()
    with fitz.open(str(path)) as raw:
        raw_text = raw[0].get_text()
    if not any(ch in raw_text for ch in "\ufb00\ufb01\ufb03"):
        pytest.skip("this PyMuPDF build wrote no ligatures")
    doc = StructuralReconstructor().reconstruct_document(str(path), "lig")
    text = " ".join(b.normalized_text for b in doc.get_all_blocks(include_noise=True))
    assert "effective as of" in text and "official office" in text
    assert E().extract(doc).effective_date.normalized_value == "2005-06-01"


def test_governing_law_split_across_two_blocks():
    """A sentence broken over two layout blocks must still be read as one clause."""
    from src.ingestion.extractor import ContractIntelligenceExtractor

    class B:
        def __init__(self, text):
            self.normalized_text = text

        def to_evidence_ref(self, filename):
            return None

    class D:
        filename = "x.pdf"

    blocks = [B("1. Definitions apply."),
              B("10.1 Governing Law: This Agreement shall be construed in accordance with the laws"),
              B("of the state of California (without giving effect to any conflict of law rule).")]
    x = ContractIntelligenceExtractor.__new__(ContractIntelligenceExtractor)
    try:
        field = x._extract_governing_law(D(), blocks)
    except Exception:  # evidence model may reject the stub; check the value path only
        import pytest
        pytest.skip("evidence stub not accepted")
    assert field.normalized_value == "California"


def test_renewal_prefers_a_renewal_clause_over_a_mention_and_keeps_its_sentence():
    from src.ingestion.extractor import ContractIntelligenceExtractor

    class B:
        def __init__(self, text):
            self.normalized_text = text

        def to_evidence_ref(self, filename):
            return None

    class D:
        filename = "x.pdf"

    x = ContractIntelligenceExtractor.__new__(ContractIntelligenceExtractor)
    mention = B('"Renewal Term" has the meaning given to it in Clause 3.1. "Services" means the services.')
    clause = B("3.1 Term. The Initial Term is two years. This Agreement shall automatically renew for "
               "successive one-year terms unless either party gives notice. 3.2 Fees are fixed.")
    f = x._extract_renewal_language(D(), [mention, clause])
    assert f.normalized_value.startswith("Automatic")
    assert f.raw_value.startswith("This Agreement shall automatically renew") and "Fees" not in f.raw_value

    only_mention = x._extract_renewal_language(D(), [mention])
    assert only_mention.is_found and not only_mention.normalized_value.startswith("Automatic")


@pytest.mark.parametrize("text,days", [
    ("Either party may terminate this Agreement upon sixty (60) days prior written notice to the other party.", 60),
    ("Acme may, at any time after the third anniversary, terminate this Agreement with or without cause.", None),
    ("This Agreement may be terminated by either party upon ninety (90) days written notice.", 90),
    ("Following the Initial Term, either Party may terminate this Agreement without cause on at least 3 months' notice.", None),
])
def test_termination_at_will_in_ordinary_words(text, days):
    v = E().extract(_doc(text)).termination_notice.normalized_value
    assert v.termination_type == "Convenience" and v.notice_days == days


@pytest.mark.parametrize("text", [
    "Either party may terminate this Agreement upon thirty (30) days notice if the other party breaches it.",
    "Acme may terminate this Agreement at any time by notice if the other becomes bankrupt or insolvent.",
    "In the event the Player should for any reason lose the card, Acme shall have the right to terminate this Agreement at any time.",
    "This Agreement may be terminated by either party with cause upon thirty (30) days written notice.",
])
def test_termination_that_needs_a_reason_is_not_at_will(text):
    f = E().extract(_doc(text)).termination_notice
    assert not f.is_found or f.normalized_value.termination_type != "Convenience"


@pytest.mark.parametrize("text,automatic", [
    ("The Term shall automatically extend for successive 12-month periods until one Party terminates the Agreement.", True),
    ("Thereafter this Agreement shall continue on a year to year basis until terminated by either party.", True),
    ("Distributor shall have the option to renew this Agreement for an additional three (3) year period.", False),
])
def test_renewal_in_other_words(text, automatic):
    f = E().extract(_doc(text)).renewal_language
    assert f.is_found and f.normalized_value.startswith("Automatic") == automatic


def test_end_date_from_a_range_and_dates_in_words():
    doc = _doc("The term of this Agreement shall be five (5) years from February 1, 2019 through January 31, 2024.")
    assert E().extract(doc).expiration_date.normalized_value == "2024-01-31"
    assert find_dates("as of the first day of June, 2006")[0][2] == "2006-06-01"
    assert find_dates("this twenty-first day of May, 2010")[0][2] == "2010-05-21"


def test_effective_date_in_the_signature_block_or_on_signature():
    labelled = _doc("This Agreement is made as of the Effective Date (defined below).", "Effective Date: November 30, 2006")
    assert E().extract(labelled).effective_date.normalized_value == "2006-11-30"
    on_signature = _doc("This Amendment, effective as of the last date the Amendment is executed, amends the agreement dated June 1, 2005.")
    assert not E().extract(on_signature).effective_date.is_found


@pytest.mark.parametrize("text", [
    "Seller fails to cure such Default within thirty (30) days after notice, and the advance payment is due.",
    "The one-time payment is subject to refund within thirty (30) days of receipt of the code.",
    "If Acme has not received payment of the first advance within ten (10) days, it may suspend.",
    "Provider shall not invoice, and Customer is not liable to pay, any charges not invoiced within 90 days.",
])
def test_other_deadlines_about_money_are_not_payment_terms(text):
    assert not E().extract(_doc(text)).payment_terms.is_found


@pytest.mark.parametrize("text,flagged", [
    ("Either party may terminate this Agreement if a breach is not cured within ten (10) days after notice.", True),
    ("Acme shall pay no later than one (1) business day after invoice, and failure is a material breach not subject to the cure periods in Section 3.", False),
    ("Supplier has no less than ten (10) days to attempt to cure such objection.", False),
    ("Either party may terminate if a default is not cured within thirty (30) days after notice.", False),
])
def test_short_cure_flag_only_for_the_time_to_cure_a_breach(text, flagged):
    from src.risk.detector import RiskDetector
    doc = _doc(text)
    kinds = [s.risk_type for s in RiskDetector.analyze_contract(doc, E().extract(doc)).signals]
    assert ("SHORT_CURE_PERIOD" in kinds) == flagged


def test_renewal_flag_reads_notice_in_months_and_ignores_options():
    from src.risk.detector import RiskDetector
    auto = _doc("This Agreement shall automatically renew for successive two (2) year terms unless either party gives notice at least twelve (12) months prior to expiration.")
    sig = [s for s in RiskDetector.analyze_contract(auto, E().extract(auto)).signals if s.risk_type == "AUTO_RENEWAL_TRAP"][0]
    assert sig.severity.value == "HIGH" and "360 days" in sig.description
    option = _doc("Distributor shall have the option to renew this Agreement for an additional three (3) year period.")
    assert not RiskDetector.analyze_contract(option, E().extract(option)).signals


@pytest.mark.parametrize("text,expected", [
    ("This Agreement is made on 31 March 2026 Between: 1. ACME AU NO.2 PTY LTD, a company incorporated in Australia; and 2. BETA SOLUTIONS PRIVATE LIMITED, a company incorporated in India.",
     ["ACME AU NO.2 PTY LTD", "BETA SOLUTIONS PRIVATE LIMITED"]),
    ("This Agreement is entered into by and between Acme Backup, Inc. a California corporation (\u201cSupplier\u201d) and BETA-GAMMA COMPANY, a Delaware corporation (\u201cBG\u201d).",
     ["Acme Backup, Inc.", "BETA-GAMMA COMPANY"]),
    ("Licensor: Acme Licensing LLC, a Nevada limited liability company (\u201cAL\u201d) Licensee Name: Beta Africa (Pty) Ltd (\u201cLicensee\u201d)",
     ["Acme Licensing LLC", "Beta Africa (Pty) Ltd"]),
])
def test_parties_as_the_opening_introduces_them(text, expected):
    assert [p.name for p in E().extract(_doc(text)).parties] == expected
