from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass

import pdfplumber


@dataclass(slots=True)
class PdfTextExtraction:
    text: str
    is_scanned: bool
    ocr_confidence: float | None
    page_count: int


def _extract_sync(pdf_bytes: bytes) -> PdfTextExtraction:
    pages_text: list[str] = []
    page_count = 0
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        page_count = len(pdf.pages)
        for page in pdf.pages:
            txt = page.extract_text(x_tolerance=2, y_tolerance=3, layout=False) or ""
            pages_text.append(txt)

    combined_digital = "\n\n".join(pages_text).strip()
    min_expected_chars = max(40, page_count * 35)
    if len(combined_digital) >= min_expected_chars:
        return PdfTextExtraction(
            text=combined_digital,
            is_scanned=False,
            ocr_confidence=None,
            page_count=page_count,
        )

    # Scanned / image-only PDF -> Convert pages via Poppler & run Tesseract OCR
    import pytesseract
    from pdf2image import convert_from_bytes

    images = convert_from_bytes(pdf_bytes, dpi=250)
    ocr_pages: list[str] = []
    confidences: list[float] = []
    for img in images:
        gray = img.convert("L")
        data = pytesseract.image_to_data(gray, output_type=pytesseract.Output.DICT)
        for conf in data.get("conf", []):
            try:
                c = float(conf)
                if c >= 0:
                    confidences.append(c)
            except (TypeError, ValueError):
                continue
        page_str = pytesseract.image_to_string(gray, config="--oem 3 --psm 6")
        ocr_pages.append(page_str)

    avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else 0.0
    ocr_text = "\n\n".join(ocr_pages).strip()
    return PdfTextExtraction(
        text=ocr_text or combined_digital,
        is_scanned=True,
        ocr_confidence=avg_conf,
        page_count=max(page_count, len(images)),
    )


async def extract_text_from_pdf(pdf_bytes: bytes) -> PdfTextExtraction:
    return await asyncio.to_thread(_extract_sync, pdf_bytes)
