"""Extraction de texte CPU-first (V05).

Ordre : couche texte native (rapide, exacte) ; OCR Tesseract seulement pour
les pages sans texte exploitable. Bibliotheques compatibles usage commercial :
pypdf (BSD), pypdfium2 (Apache/BSD), Pillow (MIT-CMU), pytesseract + Tesseract
(Apache-2.0), python-docx / openpyxl (MIT). PaddleOCR est prevu comme moteur
optionnel (``OCR_ENGINE=paddleocr``) mais n'est pas installe dans l'image Lite.
"""
from __future__ import annotations

import csv
import io
import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass

from ..contracts import OcrPage, OcrResult
from ..contracts.documents import OcrAmountWord, OcrLineCheck, OcrTable
from . import validate as v
from .intelligence import critical_ocr_lines, unreadable_amount_word

MAX_PAGES = int(os.getenv("OCR_MAX_PAGES", "50"))
MAX_PIXELS = 40_000_000
MIN_TEXT_CHARS = 20  # en dessous : page consideree comme scannee
OCR_DPI = 200
OCR_TIMEOUT_S = int(os.getenv("OCR_PAGE_TIMEOUT_S", "60"))
OCR_LINE_TIMEOUT_S = 2
OCR_LINE_LIMIT = 12
OCR_LINE_MAX_PIXELS = 1_000_000
OCR_WORD_LIMIT = 4
LANGS = os.getenv("OCR_LANGS", "fra+eng")
MAX_TABLE_CELLS = 200_000
MAX_TABLE_CHARS = 5_000_000
CSV_SAMPLE_CHARS = 8_192


@dataclass
class _TableBudget:
    error_code: str
    cells: int = 0
    chars: int = 0

    def consume_cells(self, count: int) -> None:
        # A row still needs storage when an input format supplies no cells for it.
        self.cells += max(1, count)
        if self.cells > MAX_TABLE_CELLS:
            raise v.Rejected(self.error_code)

    def collect_text(self, values: Iterable[str | None]) -> list[str | None]:
        row = []
        for value in values:
            self.chars += len(value or "")
            if self.chars > MAX_TABLE_CHARS:
                raise v.Rejected(self.error_code)
            row.append(value)
        return row


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _read_ocr_line(img, data: dict, indices: list[int], line: int, confidence: float) -> OcrLineCheck:
    import pytesseract
    from PIL import Image, ImageOps

    left = min(data["left"][i] for i in indices)
    top = min(data["top"][i] for i in indices)
    right = max(data["left"][i] + data["width"][i] for i in indices)
    bottom = max(data["top"][i] + data["height"][i] for i in indices)
    padding = max(3, (bottom - top) // 5)
    box = (max(0, left - padding), max(0, top - padding),
           min(img.width, right + padding), min(img.height, bottom + padding))
    width, height = box[2] - box[0], box[3] - box[1]
    check = OcrLineCheck(line=line, primary_confidence=confidence, text="")
    if width <= 0 or height <= 0 or width * height > OCR_LINE_MAX_PIXELS:
        return check
    crop = ImageOps.autocontrast(img.crop(box).convert("L"))
    if height < 75 and width * height * 4 <= OCR_LINE_MAX_PIXELS:
        crop = crop.resize((width * 2, height * 2), Image.Resampling.LANCZOS)
    try:
        second = pytesseract.image_to_data(
            crop, lang=LANGS, config="--psm 7", timeout=OCR_LINE_TIMEOUT_S,
            output_type=pytesseract.Output.DICT,
        )
    except RuntimeError:
        # A failed verification pass leaves the primary text and its provenance intact.
        return check
    words = [(word, float(conf)) for word, conf in zip(second["text"], second["conf"], strict=True)
             if word.strip() and float(conf) >= 0]
    if words:
        check.text = " ".join(word for word, _ in words)
        check.confidence = round(sum(conf for _, conf in words) / len(words), 1)
    return check


def _read_ocr_amount_word(img, data: dict, index: int, field: str) -> OcrAmountWord:
    import pytesseract
    from PIL import Image, ImageOps

    left, top = data["left"][index], data["top"][index]
    width, height = data["width"][index], data["height"][index]
    box = (max(0, left - 2), max(0, top - 2),
           min(img.width, left + width + 2), min(img.height, top + height + 2))
    result = OcrAmountWord(field=field, box=list(box), text="")
    width, height = box[2] - box[0], box[3] - box[1]
    if width <= 0 or height <= 0 or (3 * width + 20) * (3 * height + 20) > OCR_LINE_MAX_PIXELS:
        return result
    crop = ImageOps.autocontrast(img.crop(box).convert("L"))
    crop = crop.resize((3 * width, 3 * height), Image.Resampling.LANCZOS)
    crop = ImageOps.expand(crop, border=10, fill=255)
    try:
        reading = pytesseract.image_to_data(
            # The raw-line mode preserves isolated digits that PSM 10 can discard.
            crop, lang=LANGS, config="--psm 13 -c tessedit_char_whitelist=0123456789",
            timeout=OCR_LINE_TIMEOUT_S, output_type=pytesseract.Output.DICT,
        )
    except RuntimeError:
        return result
    words = [(word.strip(), float(conf)) for word, conf in zip(reading["text"], reading["conf"], strict=True)
             if word.strip() and float(conf) >= 0]
    if len(words) == 1:
        result.text, result.confidence = words[0]
    return result


def _ocr_image(img, number: int, review: bool, remaining: int, remaining_words: int) -> OcrPage:
    import pytesseract

    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    data = pytesseract.image_to_data(img, lang=LANGS, timeout=OCR_TIMEOUT_S,
                                     output_type=pytesseract.Output.DICT)
    confs = []
    line_key, lines = None, []
    for i, word in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if not word.strip() or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        if key != line_key:
            lines.append([])
            line_key = key
        lines[-1].append(i)
        confs.append(conf)
    raw_lines = [" ".join(data["text"][i] for i in indices) for indices in lines]
    checks = []
    if review and remaining:
        for index in critical_ocr_lines(raw_lines)[:remaining]:
            indices = lines[index]
            confidence = round(sum(float(data["conf"][i]) for i in indices) / len(indices), 1)
            check = _read_ocr_line(img, data, indices, index + 1, confidence)
            target = unreadable_amount_word([data["text"][i] for i in indices]) if remaining_words else None
            if target:
                field, word = target
                check.amount_word = _read_ocr_amount_word(img, data, indices[word], field)
                remaining_words -= 1
            checks.append(check)
    return OcrPage(number=number, text="\n".join(raw_lines), method="tesseract",
                   confidence=round(sum(confs) / len(confs), 1) if confs else None,
                   line_checks=checks)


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


def _pdf(data: bytes, review: bool) -> list[OcrPage]:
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
    remaining, remaining_words = OCR_LINE_LIMIT, OCR_WORD_LIMIT
    for idx, page in enumerate(reader.pages):
        text = (page.extract_text() or "").strip()
        if len(text) >= MIN_TEXT_CHARS:
            pages.append(OcrPage(number=idx + 1, text=text, method="text_layer"))
            continue
        if not tesseract_available():
            # A PDF page without a usable text layer needs OCR. Returning an
            # empty page here lets callers persist an unsearchable document as
            # ready, so fail before any document or vector is written.
            raise v.Rejected("ocr_unavailable")
        import pypdfium2 as pdfium

        pdfium_doc = pdfium_doc or pdfium.PdfDocument(data)
        bitmap = pdfium_doc[idx].render(scale=OCR_DPI / 72)
        img = bitmap.to_pil()
        if img.width * img.height > MAX_PIXELS:
            raise v.Rejected("image_too_large")
        ocr = _ocr_image(img, idx + 1, review, remaining, remaining_words)
        if not ocr.text.strip():
            raise v.Rejected("ocr_no_text")
        pages.append(ocr)
        remaining -= len(ocr.line_checks)
        remaining_words -= sum(check.amount_word is not None for check in ocr.line_checks)
    if pdfium_doc is not None:
        pdfium_doc.close()
    return pages


def _image(data: bytes, review: bool) -> list[OcrPage]:
    from PIL import ImageOps

    if not tesseract_available():
        raise v.Rejected("ocr_unavailable")
    img = _open_image(data)
    pages = []
    n = getattr(img, "n_frames", 1)
    if n > MAX_PAGES:
        raise v.Rejected("too_many_pages")
    remaining, remaining_words = OCR_LINE_LIMIT, OCR_WORD_LIMIT
    for frame in range(n):
        img.seek(frame)
        ocr = _ocr_image(ImageOps.exif_transpose(img), frame + 1, review, remaining, remaining_words)
        pages.append(ocr)
        remaining -= len(ocr.line_checks)
        remaining_words -= sum(check.amount_word is not None for check in ocr.line_checks)
    return pages


def _docx(data: bytes) -> list[OcrPage]:
    import docx

    doc = docx.Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    tables = []
    budget = _TableBudget("document_table_too_large")
    for table in doc.tables:
        rows = []
        for row in table.rows:
            before, after = row.grid_cols_before, row.grid_cols_after
            # python-docx expands merged cells when accessing row.cells.
            width = sum(cell.grid_span for cell in row._tr.tc_lst)
            budget.consume_cells(before + width + after)
            values = budget.collect_text(cell.text.strip() for cell in row.cells)
            row_values = [None] * before + values + [None] * after
            rows.append(row_values)
            parts.append(" | ".join(value or "" for value in values))
        if rows:
            tables.append(OcrTable(rows=rows))
    return [OcrPage(number=1, text="\n".join(parts), method="office", tables=tables)]


def _xlsx(data: bytes) -> list[OcrPage]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    pages = []
    budget = _TableBudget("spreadsheet_too_large")
    try:
        for n, ws in enumerate(wb.worksheets, start=1):
            if n > MAX_PAGES:
                raise v.Rejected("too_many_pages")
            # A declared width can cause a large allocation on the first read.
            if (ws.max_column or 0) > MAX_TABLE_CELLS - budget.cells:
                raise v.Rejected(budget.error_code)
            rows = []
            lines = [f"# {ws.title}"]
            for row in ws.iter_rows(values_only=True):
                budget.consume_cells(len(row))
                values = budget.collect_text(None if cell is None else str(cell) for cell in row)
                rows.append(values)
                if any(c is not None for c in row):
                    lines.append(" | ".join(cell or "" for cell in values))
            tables = [OcrTable(name=ws.title, rows=rows)] if rows else []
            page_text = "\n".join(lines) if len(lines) > 1 else lines[0] + "\n"
            pages.append(OcrPage(number=n, text=page_text, method="office", tables=tables))
    finally:
        wb.close()
    return pages


def _csv(data: bytes) -> list[OcrPage]:
    text = data.decode("utf-8-sig")
    try:
        delimiter = csv.Sniffer().sniff(text[:CSV_SAMPLE_CHARS], delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    budget = _TableBudget("spreadsheet_too_large")
    rows = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
            budget.consume_cells(len(row))
            rows.append(budget.collect_text(row))
    except csv.Error:
        raise v.Rejected("invalid_csv") from None
    tables = [OcrTable(rows=rows)] if rows else []
    return [OcrPage(number=1, text=text, method="text_layer", tables=tables)]


def extract(data: bytes, filename: str | None = None, max_bytes: int = v.MAX_BYTES, *,
            verify_critical: bool = False) -> OcrResult:
    checked = v.check(data, filename, max_bytes)
    warnings: list[str] = []
    if checked.mime_type == v.PDF:
        pages = _pdf(data, verify_critical)
    elif checked.mime_type in (v.PNG, v.JPEG, v.TIFF):
        pages = _image(data, verify_critical)
    elif checked.mime_type == v.DOCX:
        pages = _docx(data)
    elif checked.mime_type == v.XLSX:
        pages = _xlsx(data)
    elif checked.mime_type == v.CSV:
        pages = _csv(data)
    else:
        pages = [OcrPage(number=1, text=data.decode("utf-8"), method="text_layer")]
    if not any(p.text.strip() for p in pages):
        warnings.append("aucun texte extrait")
    return OcrResult(mime_type=checked.mime_type, pages=pages,
                     languages=LANGS.replace("+", ",").split(","), warnings=warnings)
