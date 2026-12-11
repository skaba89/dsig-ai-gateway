"""V05 : validation et extraction sur documents representatifs generes.

Les cas OCR exigent Tesseract (installe dans la CI d'integration et dans
l'image) ; ils sont marques ``integration`` pour ne jamais etre ignores en CI.
"""
from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path

import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts.documents import OcrPage
from gateway.documents import extract as extraction
from gateway.documents import validate as v
from gateway.documents.extract import extract
from gateway.documents.isolate import extract_isolated
from gateway.main import create_app

FONT_CANDIDATES = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"]
PHRASE = "Facture DSIG numero 2026 montant total"


def font(size=40):
    from PIL import ImageFont

    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    pytest.skip("aucune police TrueType")


def text_pdf(lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for i, line in enumerate(lines):
        c.drawString(72, 750 - 20 * i, line)
    c.showPage()
    c.drawString(72, 750, "Deuxieme page : conditions de paiement a trente jours.")
    c.save()
    return buf.getvalue()


def scanned_image(text: str = PHRASE):
    from PIL import Image, ImageDraw

    img = Image.new("L", (1700, 300), 255)
    ImageDraw.Draw(img).text((40, 110), text, fill=0, font=font())
    return img


def png_bytes() -> bytes:
    buf = io.BytesIO()
    scanned_image().save(buf, format="PNG")
    return buf.getvalue()


def scanned_pdf() -> bytes:
    buf = io.BytesIO()
    scanned_image().convert("RGB").save(buf, format="PDF", resolution=200)
    return buf.getvalue()


def docx_bytes() -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph("Contrat de prestation DSIG")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text = "Montant"
    t.rows[0].cells[1].text = "1 500 000 GNF"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def xlsx_bytes() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock"
    ws.append(["Article", "Quantite"])
    ws.append(["Ciment", 42])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


# --- validation (sans OCR) --------------------------------------------------

def test_type_detected_from_bytes_not_extension():
    assert v.check(text_pdf(["x"]), "photo.jpg").mime_type == v.PDF
    assert v.check(b"hello", "evil.pdf").mime_type == v.TEXT
    with pytest.raises(v.Rejected) as e:
        v.check(b"\x00\x01\x02binary", "a.txt")
    assert e.value.code == "unsupported_type"


@pytest.mark.parametrize("name,expected", [
    ("../../etc/passwd", "passwd"), ("C:\\x\\rapport.pdf", "rapport.pdf"),
    ("<script>.pdf", "_script_.pdf"), ("", "document"), ("...", "document"),
])
def test_filename_sanitized(name, expected):
    assert v.safe_filename(name) == expected


def test_size_limits():
    with pytest.raises(v.Rejected, match="empty_file"):
        v.check(b"", "a")
    with pytest.raises(v.Rejected, match="file_too_large"):
        v.check(b"a" * 101, "a", max_bytes=100)


def test_zip_bomb_rejected():
    bomb = zip_bytes({"[Content_Types].xml": b"<x/>", "word/document.xml": b"0" * 20_000_000})
    with pytest.raises(v.Rejected, match="archive_bomb_suspected"):
        v.check(bomb, "bomb.docx")


def test_macro_document_rejected():
    doc = zip_bytes({"[Content_Types].xml": b"<x/>", "word/document.xml": b"<w/>",
                     "word/vbaProject.bin": b"macro"})
    with pytest.raises(v.Rejected, match="macro_document"):
        v.check(doc, "a.docm")


def test_zip_path_traversal_rejected():
    evil = zip_bytes({"[Content_Types].xml": b"<x/>", "../../evil.sh": b"rm -rf /"})
    with pytest.raises(v.Rejected, match="archive_path_traversal"):
        v.check(evil, "a.docx")


def test_encrypted_pdf_rejected():
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pdf(["secret"]))))
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(v.Rejected, match="encrypted_pdf"):
        extract(buf.getvalue(), "a.pdf")


def test_corrupt_pdf_rejected():
    with pytest.raises(v.Rejected):
        extract(b"%PDF-1.7\n garbage garbage", "a.pdf")


# --- extraction sans OCR ----------------------------------------------------

def test_text_pdf_uses_text_layer_per_page():
    r = extract(text_pdf(["Rapport trimestriel DSIG Consulting", "Chiffre d'affaires en hausse"]), "r.pdf")
    assert [p.method for p in r.pages] == ["text_layer", "text_layer"]
    assert "Rapport trimestriel" in r.pages[0].text and "trente jours" in r.pages[1].text


def test_docx_with_table():
    r = extract(docx_bytes(), "c.docx")
    assert r.mime_type == v.DOCX and "Contrat de prestation" in r.text and "1 500 000 GNF" in r.text
    assert r.pages[0].tables[0].rows == [["Montant", "1 500 000 GNF"]]


def test_xlsx_sheets_as_pages():
    r = extract(xlsx_bytes(), "s.xlsx")
    assert r.pages[0].text.startswith("# Stock") and "Ciment | 42" in r.pages[0].text
    assert r.pages[0].tables[0].name == "Stock"
    assert r.pages[0].tables[0].rows == [["Article", "Quantite"], ["Ciment", "42"]]


def test_xlsx_preserves_coordinates_without_evaluating_formulas():
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Budget", "Montant"])
    sheet["B3"] = "=10+20"
    sheet["A3"] = "Prevision"
    book.create_sheet("Depenses").append(["Compte", "Valeur"])
    buf = io.BytesIO()
    book.save(buf)
    pages = extract(buf.getvalue(), "budget.xlsx").pages
    assert pages[0].tables[0].rows == [["Budget", "Montant"], [None, None], ["Prevision", None]]
    assert pages[1].tables[0].name == "Depenses"
    assert "Prevision | " in pages[0].text and "=10+20" not in pages[0].text


@pytest.mark.parametrize(
    "filename,raw,rows",
    [
        ("stocks.csv", 'Article,Quantite\r\n"Vis, 3 mm",42\r\n', [["Article", "Quantite"], ["Vis, 3 mm", "42"]]),
        ("budget.CSV", '\ufeffPoste;Montant\n"Fournitures\nT1";120\n', [["Poste", "Montant"], ["Fournitures\nT1", "120"]]),
        ("mouvements.csv", "Article\tQuantite\nDisque\t7\n", [["Article", "Quantite"], ["Disque", "7"]]),
    ],
)
def test_csv_parses_dialects_without_flattening_cells(filename, raw, rows):
    result = extract(raw.encode("utf-8"), filename)
    assert result.mime_type == v.CSV
    assert result.pages[0].tables[0].rows == rows
    assert result.text == raw.removeprefix("\ufeff")


def test_csv_rejects_malformed_rows_and_does_not_override_binary_signature():
    with pytest.raises(v.Rejected, match="invalid_csv"):
        extract(b'Item,Value\n"unclosed,1', "broken.csv")
    assert extract(docx_bytes(), "contrat.csv").mime_type == v.DOCX


@pytest.mark.parametrize(
    "filename,data,error_code",
    [
        ("contrat.docx", docx_bytes, "document_table_too_large"),
        ("budget.xlsx", xlsx_bytes, "spreadsheet_too_large"),
        ("articles.csv", lambda: b"Article,Quantite\nCiment,42\n", "spreadsheet_too_large"),
    ],
)
def test_tabular_budgets_reject_excess_cells_and_chars(monkeypatch, filename, data, error_code):
    content = data()
    with monkeypatch.context() as limits:
        limits.setattr(extraction, "MAX_TABLE_CELLS", 1)
        with pytest.raises(v.Rejected, match=error_code):
            extract(content, filename)
    monkeypatch.setattr(extraction, "MAX_TABLE_CHARS", 3)
    with pytest.raises(v.Rejected, match=error_code):
        extract(content, filename)


def test_plain_text():
    assert extract(b"Bonjour Conakry", "a.txt").text == "Bonjour Conakry"


def test_whitespace_text_document_remains_valid_without_ocr():
    result = extract(b"  \n\t", "notes.txt")
    assert result.mime_type == v.TEXT
    assert result.pages[0].method == "text_layer"
    assert result.warnings == ["aucun texte extrait"]


def test_isolated_process_returns_same_result():
    r = extract_isolated(docx_bytes(), "c.docx", v.MAX_BYTES, timeout_s=60)
    assert "Contrat de prestation" in r.text
    assert r.pages[0].tables[0].rows == [["Montant", "1 500 000 GNF"]]


def test_isolated_process_propagates_rejection():
    with pytest.raises(v.Rejected, match="unsupported_type"):
        extract_isolated(b"\x00\x00binary", "x", v.MAX_BYTES, timeout_s=60)


# --- OCR (Tesseract reel) ----------------------------------------------------

def _words_found(text: str) -> float:
    expected = PHRASE.lower().split()
    got = text.lower()
    return sum(w in got for w in expected) / len(expected)


@pytest.mark.integration
def test_ocr_png():
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract absent")
    r = extract(png_bytes(), "scan.png")
    assert r.pages[0].method == "tesseract"
    assert _words_found(r.pages[0].text) >= 0.8, r.pages[0].text
    assert r.pages[0].confidence and r.pages[0].confidence > 60


@pytest.mark.integration
def test_ocr_scanned_pdf_falls_back_to_tesseract():
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract absent")
    r = extract(scanned_pdf(), "scan.pdf")
    assert r.pages[0].method == "tesseract"
    assert _words_found(r.pages[0].text) >= 0.8, r.pages[0].text


def test_scanned_pdf_rejected_when_tesseract_is_unavailable(monkeypatch):
    monkeypatch.setattr(extraction, "tesseract_available", lambda: False)
    with pytest.raises(v.Rejected, match="ocr_unavailable"):
        extract(scanned_pdf(), "scan.pdf")


def test_scanned_pdf_rejected_when_ocr_extracts_no_text(monkeypatch):
    monkeypatch.setattr(extraction, "tesseract_available", lambda: True)
    monkeypatch.setattr(extraction, "_ocr_image", lambda *args: OcrPage(number=1, text=" ", method="tesseract"))
    with pytest.raises(v.Rejected, match="ocr_no_text"):
        extract(scanned_pdf(), "scan.pdf")


@pytest.mark.integration
@pytest.mark.parametrize("digit", list("0123456789"))
def test_crop_tesseract_reads_the_digit_from_pixels(digit):
    from PIL import Image, ImageDraw

    assert shutil.which("tesseract"), "Tesseract est requis pour la relecture recadrée"
    pixels = Image.new("L", (180, 90), 255)
    draw = ImageDraw.Draw(pixels)
    typeface = font(42)
    draw.text((64, 15), digit, font=typeface, fill=0)
    left, top, right, bottom = draw.textbbox((64, 15), digit, font=typeface)
    read = extraction._read_ocr_amount_word(pixels, {
        "left": [left], "top": [top], "width": [right - left], "height": [bottom - top],
    }, 0, "tva")
    assert read.text == digit
    assert read.confidence is not None
    assert read.method == "tesseract_numeric_word"


@pytest.mark.integration
@pytest.mark.parametrize(
    "kind,format_,lines",
    [
        ("facture", "PNG", ("FACTURE DSIG", "REFERENCE F2026", "TOTAL 125000 GNF")),
        ("contrat", "PDF", ("CONTRAT DE SERVICES", "FOURNISSEUR SIMANDOU", "DUREE 24 MOIS")),
        ("commande", "PNG", ("BON DE COMMANDE", "ARTICLE CIMENT", "QUANTITE 42")),
        ("livraison", "PDF", ("BON DE LIVRAISON", "DESTINATION KANKAN", "QUANTITE 84")),
        ("appel-offres", "PDF", ("APPEL OFFRES PUBLIC", "CERTIFICAT FISCAL", "MARCHE ROUTIER")),
        ("administratif", "PNG", ("ATTESTATION ADMINISTRATIVE", "COMMUNE DE MATAM", "DOSSIER ADMIN2026")),
        ("finance", "PNG", ("TABLEAU FINANCIER", "RECETTES 850000 GNF", "DEPENSES 620000 GNF")),
    ],
)
def test_ocr_synthetic_corpus(kind, format_, lines):
    assert shutil.which("tesseract"), "Tesseract est requis pour qualifier le corpus"
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1450, 460), "white")
    canvas = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        canvas.text((75, 65 + 105 * index), line, fill="black", font=font(46))
    buf = io.BytesIO()
    save_options = {"resolution": 200} if format_ == "PDF" else {}
    image.save(buf, format=format_, **save_options)
    result = extract_isolated(buf.getvalue(), f"{kind}.{format_.lower()}", v.MAX_BYTES)
    page = result.pages[0]
    assert page.method == "tesseract"
    assert page.confidence is not None and page.confidence >= 60
    normalized = " ".join(page.text.upper().split())
    matched = sum(line in normalized for line in lines)
    assert matched == len(lines), f"{kind}: {matched}/{len(lines)} champs exacts, texte: {page.text!r}"


@pytest.mark.integration
def test_decompression_bomb_image_rejected():
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract absent")
    from PIL import Image

    buf = io.BytesIO()
    Image.new("1", (10_000, 10_000)).save(buf, format="PNG")  # 100 Mpx, quelques Ko
    with pytest.raises(v.Rejected, match="image_too_large"):
        extract(buf.getvalue(), "bomb.png")


# --- API ---------------------------------------------------------------------

@pytest.fixture
def api(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kb", "scopes": ["documents:write"],
         "sha256": digest(V2_KEY)}]}))
    with TestClient(create_app(Settings(keys_file=p), httpx.MockTransport(fake_ollama.handler))) as c:
        yield c


def test_api_extract_docx(api):
    r = api.post("/v1/documents/extract", files={"file": ("c.docx", docx_bytes(), "application/pdf")},
                 headers=bearer(V2_KEY))
    assert r.status_code == 200, r.text
    assert r.json()["mime_type"] == v.DOCX  # Content-Type client ignore
    assert r.json()["pages"][0]["tables"][0]["rows"] == [["Montant", "1 500 000 GNF"]]


def test_api_extract_csv_and_preserves_legacy_text_shape(api):
    text = "Poste;Montant\nTransport;50000\n"
    csv_result = api.post("/v1/documents/extract", files={"file": ("budget.csv", text, "text/plain")},
                          headers=bearer(V2_KEY))
    assert csv_result.status_code == 200, csv_result.text
    assert csv_result.json()["mime_type"] == v.CSV
    assert csv_result.json()["pages"][0]["tables"][0]["rows"] == [["Poste", "Montant"], ["Transport", "50000"]]
    text_result = api.post("/v1/documents/extract", files={"file": ("budget.txt", text, "text/csv")},
                           headers=bearer(V2_KEY))
    assert text_result.status_code == 200, text_result.text
    assert text_result.json()["mime_type"] == v.TEXT
    assert text_result.json()["pages"] == [{"number": 1, "text": text, "method": "text_layer", "confidence": None}]


def test_api_rejects_unsupported(api):
    r = api.post("/v1/documents/extract", files={"file": ("x.exe", b"MZ\x00\x00", "application/pdf")},
                 headers=bearer(V2_KEY))
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_type"


def test_api_upload_over_limit_rejected_before_reading(api):
    big = b"a" * (v.MAX_BYTES + 200_000)
    r = api.post("/v1/documents/extract", files={"file": ("a.txt", big, "text/plain")}, headers=bearer(V2_KEY))
    assert r.status_code == 413


def test_api_requires_scope(client):
    r = client.post("/v1/documents/extract", files={"file": ("a.txt", b"x", "text/plain")},
                    headers=bearer(V2_KEY))
    assert r.status_code == 403
