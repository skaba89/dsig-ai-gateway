"""Extraction de texte CPU-first (V05).

Ordre : couche texte native (rapide, exacte) ; OCR Tesseract seulement pour
les pages sans texte exploitable. Bibliotheques compatibles usage commercial :
pypdf (BSD), pypdfium2 (Apache/BSD), Pillow (MIT-CMU), pytesseract + Tesseract
(Apache-2.0), python-docx / openpyxl (MIT). PaddleOCR est prevu comme moteur
optionnel (``OCR_ENGINE=paddleocr``) mais n'est pas installe dans l'image Lite.
"""
from __future__ import annotations

import io
import os
import shutil

from ..contracts import OcrPage, OcrResult
from . import validate as v

MAX_PAGES = int(os.getenv("OCR_MAX_PAGES", "50"))
MAX_PIXELS = 40_000_000
MIN_TEXT_CHARS = 20  # en dessous : page consideree comme scannee
OCR_DPI = 200
OCR_TIMEOUT_S = int(os.getenv("OCR_PAGE_TIMEOUT_S", "60"))
LANGS = os.getenv("OCR_LANGS", "fra+eng")
MAX_XLSX_CELLS = 200_000


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _ocr_image(img) -> tuple[str, float | None]:
    import pytesseract

    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    data = pytesseract.image_to_data(img, lang=LANGS, timeout=OCR_TIMEOUT_S,
                                     output_type=pytesseract.Output.DICT)
    words, confs = [], []
    line_key, lines = None, []
    for i, word in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if not word.strip() or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        if key != line_key and words:
            lines.append(" ".join(words))
            words = []
        line_key = key
        words.append(word)
        confs.append(conf)
    if words:
        lines.append(" ".join(words))
    return "\n".join(lines), (round(sum(confs) / len(confs), 1) if confs else None)


def _open_image(data: bytes):
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError:
        raise v.Rejected("image_too_large") from None
    except Exception:  # noqa: BLE001
        raise v.Rejected("corrupt_image") from None
    return img


def _pdf(data: bytes, warnings: list[str]) -> list[OcrPage]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise v.Rejected("encrypted_pdf")
        count = len(reader.pages)
    except PdfReadError:
        raise v.Rejected("corrupt_pdf") from None
    if count > MAX_PAGES:
        raise v.Rejected("too_many_pages")
    pages: list[OcrPage] = []
    pdfium_doc = None
    for idx, page in enumerate(reader.pages):
        text = (page.extract_text() or "").strip()
        if len(text) >= MIN_TEXT_CHARS:
            pages.append(OcrPage(number=idx + 1, text=text, method="text_layer"))
            continue
        if not tesseract_available():
            warnings.append(f"page {idx + 1}: pas de couche texte et OCR indisponible")
            pages.append(OcrPage(number=idx + 1, text=text, method="text_layer"))
            continue
        import pypdfium2 as pdfium

        pdfium_doc = pdfium_doc or pdfium.PdfDocument(data)
        bitmap = pdfium_doc[idx].render(scale=OCR_DPI / 72)
        img = bitmap.to_pil()
        if img.width * img.height > MAX_PIXELS:
            raise v.Rejected("image_too_large")
        ocr_text, conf = _ocr_image(img)
        pages.append(OcrPage(number=idx + 1, text=ocr_text, method="tesseract", confidence=conf))
    if pdfium_doc is not None:
        pdfium_doc.close()
    return pages


def _image(data: bytes, warnings: list[str]) -> list[OcrPage]:
    if not tesseract_available():
        raise v.Rejected("ocr_unavailable")
    img = _open_image(data)
    pages = []
    n = getattr(img, "n_frames", 1)
    if n > MAX_PAGES:
        raise v.Rejected("too_many_pages")
    for frame in range(n):
        img.seek(frame)
        text, conf = _ocr_image(img.copy())
        pages.append(OcrPage(number=frame + 1, text=text, method="tesseract", confidence=conf))
    return pages


def _docx(data: bytes) -> list[OcrPage]:
    import docx

    doc = docx.Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return [OcrPage(number=1, text="\n".join(parts), method="office")]


def _xlsx(data: bytes) -> list[OcrPage]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    pages, cells = [], 0
    try:
        for n, ws in enumerate(wb.worksheets, start=1):
            if n > MAX_PAGES:
                raise v.Rejected("too_many_pages")
            rows = []
            for row in ws.iter_rows(values_only=True):
                cells += len(row)
                if cells > MAX_XLSX_CELLS:
                    raise v.Rejected("spreadsheet_too_large")
                if any(c is not None for c in row):
                    rows.append(" | ".join("" if c is None else str(c) for c in row))
            pages.append(OcrPage(number=n, text=f"# {ws.title}\n" + "\n".join(rows), method="office"))
    finally:
        wb.close()
    return pages


def extract(data: bytes, filename: str | None = None, max_bytes: int = v.MAX_BYTES) -> OcrResult:
    checked = v.check(data, filename, max_bytes)
    warnings: list[str] = []
    if checked.mime_type == v.PDF:
        pages = _pdf(data, warnings)
    elif checked.mime_type in (v.PNG, v.JPEG, v.TIFF):
        pages = _image(data, warnings)
    elif checked.mime_type == v.DOCX:
        pages = _docx(data)
    elif checked.mime_type == v.XLSX:
        pages = _xlsx(data)
    else:
        pages = [OcrPage(number=1, text=data.decode("utf-8"), method="text_layer")]
    if not any(p.text.strip() for p in pages):
        warnings.append("aucun texte extrait")
    return OcrResult(mime_type=checked.mime_type, pages=pages,
                     languages=LANGS.replace("+", ",").split(","), warnings=warnings)
