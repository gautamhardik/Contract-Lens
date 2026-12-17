"""OCR for scanned contracts, using free services only.

Each page is rendered to a JPEG with PyMuPDF and sent to an OCR service one page at a
time (OCR.space's free tier accepts at most 1 MB and 3 pages per request, so single
pages stay inside it). The recognised lines are written back into a copy of the PDF as
an invisible text layer at the positions the service reports, and the normal parser
then reads that copy: citations keep page numbers and approximate bounding boxes.

Providers (OCR_PROVIDER):
- "ocrspace" (default when OCR_SPACE_API_KEY is set): OCR.space free API key
  (25,000 requests/month; sign up with an email address, no card).
- "nvidia": the vision-language model on build.nvidia.com (free, rate-limited), using
  NVIDIA_API_KEY. Returns text without positions, so lines are laid out top to bottom.
- "none": no OCR; scanned PDFs are rejected with a clear message.
"""
from __future__ import annotations

import base64
import logging
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import httpx

from src.env import env, env_int
from src.storage.base import UploadRejected

logger = logging.getLogger("contractlens.ocr")

MAX_JPEG_BYTES = 950_000   # OCR.space free limit is 1 MB per file


@dataclass
class OcrLine:
    text: str
    # Position in image pixels; None when the service gives no coordinates.
    x0: Optional[float] = None
    y0: Optional[float] = None
    x1: Optional[float] = None
    y1: Optional[float] = None


class OcrProvider:
    name = "base"

    def read_page(self, jpeg: bytes) -> List[OcrLine]:
        raise NotImplementedError


class OcrSpaceProvider(OcrProvider):
    """https://ocr.space/ocrapi (free key: 25,000 requests a month)."""
    name = "ocrspace"
    URL = "https://api.ocr.space/parse/image"

    def __init__(self, api_key: str, timeout: float = 60.0):
        self.api_key = api_key
        self.timeout = timeout

    def read_page(self, jpeg: bytes) -> List[OcrLine]:
        form = {
            "apikey": self.api_key,
            "base64Image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
            "language": "eng",
            "isOverlayRequired": "true",
            "OCREngine": "2",
            "scale": "true",
        }
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                r = httpx.post(self.URL, data=form, timeout=self.timeout)
                if r.status_code >= 500 or r.status_code == 429:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                data = r.json()
                break
            except (httpx.HTTPError, ValueError) as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        else:
            raise UploadRejected(f"OCR service unavailable: {type(last_err).__name__}")
        if data.get("IsErroredOnProcessing"):
            msg = data.get("ErrorMessage") or "unknown error"
            raise UploadRejected(f"OCR failed: {msg if isinstance(msg, str) else '; '.join(map(str, msg))}")
        lines: List[OcrLine] = []
        for result in data.get("ParsedResults") or []:
            overlay = (result.get("TextOverlay") or {}).get("Lines") or []
            if overlay:
                for ln in overlay:
                    words = ln.get("Words") or []
                    text = (ln.get("LineText") or " ".join(w.get("WordText", "") for w in words)).strip()
                    if not text:
                        continue
                    if words:
                        x0 = min(w["Left"] for w in words)
                        y0 = min(w["Top"] for w in words)
                        x1 = max(w["Left"] + w["Width"] for w in words)
                        y1 = max(w["Top"] + w["Height"] for w in words)
                        lines.append(OcrLine(text, x0, y0, x1, y1))
                    else:
                        lines.append(OcrLine(text))
            else:
                lines.extend(OcrLine(t.strip()) for t in (result.get("ParsedText") or "").splitlines() if t.strip())
        return lines


class NvidiaVisionProvider(OcrProvider):
    """A vision-language chat model on build.nvidia.com (OpenAI-compatible API)."""
    name = "nvidia"
    URL = "https://integrate.api.nvidia.com/v1/chat/completions"
    PROMPT = ("Transcribe all text on this contract page exactly as written, line by line. "
              "Do not summarise, translate or add anything. Output only the text.")

    def __init__(self, api_key: str, model: str, timeout: float = 90.0):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    def read_page(self, jpeg: bytes) -> List[OcrLine]:
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 4096,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": self.PROMPT},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}},
            ]}],
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                r = httpx.post(self.URL, json=payload, headers=headers, timeout=self.timeout)
                if r.status_code == 429 or r.status_code >= 500:
                    wait = float(r.headers.get("Retry-After") or 2 * (attempt + 1))
                    time.sleep(min(wait, 20))
                    last_err = RuntimeError(f"HTTP {r.status_code}")
                    continue
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"] or ""
                return [OcrLine(t.rstrip()) for t in text.splitlines() if t.strip()]
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        raise UploadRejected(f"OCR service unavailable: {type(last_err).__name__}")


def get_provider() -> Optional[OcrProvider]:
    choice = env("OCR_PROVIDER", "").lower()
    if choice == "none":
        return None
    if choice in ("", "ocrspace") and env("OCR_SPACE_API_KEY"):
        return OcrSpaceProvider(env("OCR_SPACE_API_KEY"))
    if choice == "nvidia" and env("NVIDIA_API_KEY"):
        model = env("NVIDIA_OCR_MODEL") or env("NVIDIA_MODEL_NAME")
        if model:
            return NvidiaVisionProvider(env("NVIDIA_API_KEY"), model)
    return None


def _page_jpeg(page, dpi: int = 150) -> tuple:
    """Render a page to JPEG under the size limit; returns (bytes, scale px->pt)."""
    import fitz  # PyMuPDF
    for d in (dpi, 120, 100, 80):
        pix = page.get_pixmap(dpi=d, colorspace=fitz.csGRAY)
        for quality in (80, 65, 50):
            data = pix.tobytes("jpeg", jpg_quality=quality)
            if len(data) <= MAX_JPEG_BYTES:
                return data, 72.0 / d
    raise UploadRejected("A page is too large to send to the OCR service.")


def add_text_layer(pdf_path: Path, provider: OcrProvider) -> str:
    """Copy of the PDF with an invisible OCR text layer on every page; returns its path."""
    import fitz  # PyMuPDF
    max_pages = env_int("CONTRACTLENS_MAX_OCR_PAGES", 40)
    # Stop before a hosted function's time limit (300 s on Vercel) with a clear message.
    deadline = time.monotonic() + env_int("CONTRACTLENS_OCR_BUDGET_SECONDS", 240)
    src = fitz.open(str(pdf_path))
    try:
        if src.page_count > max_pages:
            raise UploadRejected(
                f"'{pdf_path.name}' is scanned and has {src.page_count} pages; OCR is limited to {max_pages} pages.")
        for page in src:
            if len(page.get_text().strip()) >= 50:
                continue  # this page already has a text layer (mixed scanned/digital PDF)
            if time.monotonic() > deadline:
                raise UploadRejected(
                    f"OCR of '{pdf_path.name}' took too long; try a shorter scan (page {page.number + 1} "
                    f"of {src.page_count} reached).")
            jpeg, scale = _page_jpeg(page)
            lines = provider.read_page(jpeg)
            y_cursor = 48.0
            for ln in lines:
                text = ln.text.encode("latin-1", "replace").decode("latin-1")  # built-in font is Latin-1
                if ln.x0 is not None:
                    height = max(4.0, (ln.y1 - ln.y0) * scale)
                    point = fitz.Point(ln.x0 * scale, ln.y1 * scale - 0.2 * height)
                    fontsize = max(4.0, min(24.0, 0.85 * height))
                else:  # no coordinates: lay lines out from the top of the page
                    fontsize, point = 9.0, fitz.Point(48.0, y_cursor)
                    y_cursor += 12.0
                page.insert_text(point, text, fontsize=fontsize, fontname="helv", render_mode=3)
        fd, out = tempfile.mkstemp(suffix=".pdf", prefix="ocr_")
        import os
        os.close(fd)
        src.save(out, garbage=3, deflate=True)
        logger.info("OCR (%s) added a text layer to %d pages of %s", provider.name, src.page_count, pdf_path.name)
        return out
    finally:
        src.close()
