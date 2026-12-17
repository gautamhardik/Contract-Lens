"""OCR fallback for scanned PDFs (offline: a fake provider stands in for the service)."""
from __future__ import annotations

import fitz
import pytest

from src.api import corpus_store
from src.ingestion import ocr
from src.storage.base import UploadRejected

LINES = [
    "NORTHWIND SERVICES AGREEMENT",
    "1. Payment. Customer shall pay each invoice within thirty (30) days of receipt.",
    "2. Governing Law. This Agreement is governed by the laws of the State of Delaware.",
]


def _scanned_pdf(path):
    """A PDF whose only content is a picture of text (no text layer)."""
    src = fitz.open()
    page = src.new_page()
    for i, line in enumerate(LINES):
        page.insert_text((60, 80 + 30 * i), line, fontsize=10)
    pix = page.get_pixmap(dpi=150)
    scan = fitz.open()
    sp = scan.new_page(width=page.rect.width, height=page.rect.height)
    sp.insert_image(sp.rect, pixmap=pix)
    scan.save(str(path))
    return path


class FakeOcr(ocr.OcrProvider):
    name = "fake"

    def __init__(self, with_boxes=True):
        self.with_boxes = with_boxes
        self.pages = 0

    def read_page(self, jpeg):
        assert jpeg[:2] == b"\xff\xd8" and len(jpeg) <= ocr.MAX_JPEG_BYTES
        self.pages += 1
        s = 150 / 72  # image pixels per PDF point at 150 dpi
        if not self.with_boxes:
            return [ocr.OcrLine(t) for t in LINES]
        return [ocr.OcrLine(t, 60 * s, (70 + 30 * i) * s, 500 * s, (82 + 30 * i) * s) for i, t in enumerate(LINES)]


def test_scanned_pdf_is_read_through_ocr_with_positions(tmp_path, monkeypatch):
    fake = FakeOcr()
    monkeypatch.setattr(ocr, "get_provider", lambda: fake)
    pdf = _scanned_pdf(tmp_path / "scanned.pdf")
    assert fitz.open(str(pdf))[0].get_text().strip() == ""

    doc = corpus_store.parse_pdf(str(pdf), "doc_99", use_cache=False)
    blocks = [b for pg in doc.pages for b in pg.blocks]
    assert fake.pages == 1 and doc.filename == "scanned.pdf"
    assert [b.normalized_text for b in blocks][0] == LINES[0]
    assert abs(blocks[1].bbox.y0 - 100) < 5 and abs(blocks[1].bbox.x0 - 60) < 2  # where the line was drawn

    intel = corpus_store.CorpusIngestor().analyze(doc).intelligence
    assert intel.governing_law.normalized_value == "Delaware"
    assert intel.payment_terms.normalized_value.payment_days == 30


def test_ocr_without_positions_still_yields_text(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "get_provider", lambda: FakeOcr(with_boxes=False))
    doc = corpus_store.parse_pdf(str(_scanned_pdf(tmp_path / "s.pdf")), "doc_98", use_cache=False)
    text = " ".join(b.normalized_text for pg in doc.pages for b in pg.blocks)
    assert "Governing Law" in text and "thirty (30) days" in text


def test_scanned_pdf_rejected_without_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "get_provider", lambda: None)
    with pytest.raises(UploadRejected, match="scanned"):
        corpus_store.parse_pdf(str(_scanned_pdf(tmp_path / "s.pdf")), "doc_97", use_cache=False)


def test_scanned_pdf_page_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTRACTLENS_MAX_OCR_PAGES", "0")
    with pytest.raises(UploadRejected, match="OCR is limited"):
        ocr.add_text_layer(_scanned_pdf(tmp_path / "s.pdf"), FakeOcr())


def test_provider_selection(monkeypatch):
    for k in ("OCR_PROVIDER", "OCR_SPACE_API_KEY", "NVIDIA_OCR_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert ocr.get_provider() is None
    monkeypatch.setenv("OCR_SPACE_API_KEY", "k")
    assert isinstance(ocr.get_provider(), ocr.OcrSpaceProvider)
    monkeypatch.setenv("OCR_PROVIDER", "none")
    assert ocr.get_provider() is None
    monkeypatch.setenv("OCR_PROVIDER", "nvidia")
    monkeypatch.setenv("NVIDIA_API_KEY", "k")
    monkeypatch.setenv("NVIDIA_OCR_MODEL", "some/vision-model")
    assert isinstance(ocr.get_provider(), ocr.NvidiaVisionProvider)


def test_pages_with_text_are_not_ocrd(tmp_path):
    """A mixed PDF: page 1 has a text layer, page 2 is a scan. Only page 2 is sent."""
    pdf = _scanned_pdf(tmp_path / "scan.pdf")
    doc = fitz.open(str(pdf))
    text_page = doc.new_page(pno=0)
    text_page.insert_text((60, 80), "This page already has a real text layer with enough characters.", fontsize=10)
    mixed = tmp_path / "mixed.pdf"
    doc.save(str(mixed))
    fake = FakeOcr()
    out = ocr.add_text_layer(mixed, fake)
    try:
        assert fake.pages == 1
        assert fitz.open(out)[0].get_text().count("real text layer") == 1
    finally:
        import os
        os.remove(out)
