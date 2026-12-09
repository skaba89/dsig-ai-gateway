"""V23 : evaluation mesuree de l'intelligence documentaire (type + champs).

Chaque document du corpus annote (``corpus.py``) est rendu en PDF texte, en DOCX
et en scan (image PNG lue par Tesseract REEL), puis passe par la vraie chaine :
``extract`` (V05) puis ``analyze`` (V23). Les metriques et les erreurs sont
ecrites dans ``reports/doc-eval-<format>.json`` (artefact de la CI ``doc-eval``).

Seuils fixes AVANT la premiere mesure, jamais abaisses pour obtenir un vert :
- PDF texte et DOCX : exactitude du type >= 0,95 et F1 des champs >= 0,95 ;
- scan Tesseract : exactitude du type >= 0,90 et F1 des champs >= 0,85.
"""
from __future__ import annotations

import io
import json
import shutil
import time
from pathlib import Path

import pytest
from doc_eval.corpus import Doc, build
from gateway.documents.extract import extract
from gateway.documents.intelligence import analyze

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"]
THRESHOLDS = {"pdf_texte": (0.95, 0.95), "docx": (0.95, 0.95), "scan": (0.90, 0.85)}
CORPUS = build()


def render_pdf(doc: Doc) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(doc.lines):
        c.drawString(50, 800 - 16 * i, line)
    c.save()
    return buf.getvalue()


def render_docx(doc: Doc) -> bytes:
    import docx

    d = docx.Document()
    for line in doc.lines:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def render_scan(doc: Doc, index: int) -> bytes:
    """Page scannee synthetique a ~200 dpi ; une page sur deux legerement inclinee."""
    from PIL import Image, ImageDraw, ImageFont

    path = next((f for f in FONTS if Path(f).exists()), None)
    if path is None:
        pytest.skip("aucune police TrueType")
    font = ImageFont.truetype(path, 30)
    img = Image.new("L", (2100, 120 + 52 * len(doc.lines)), 255)
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(doc.lines):
        draw.text((60, 60 + 52 * i), line, fill=0, font=font)
    if index % 2:
        img = img.rotate(0.4, expand=True, fillcolor=255)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


RENDER = {
    "pdf_texte": (lambda doc, i: render_pdf(doc), "doc.pdf"),
    "docx": (lambda doc, i: render_docx(doc), "doc.docx"),
    "scan": (render_scan, "scan.png"),
}


def evaluate(fmt: str) -> dict:
    render, filename = RENDER[fmt]
    tp = fp = fn = kinds_ok = 0
    errors: list[dict] = []
    started = time.perf_counter()
    for i, doc in enumerate(CORPUS):
        analysis = analyze(extract(render(doc, i), filename))
        got = {f.name: f.value for f in analysis.fields}
        kinds_ok += analysis.kind == doc.kind
        if analysis.kind != doc.kind:
            errors.append({"doc": doc.id, "type_attendu": doc.kind, "type_obtenu": analysis.kind})
        for name in sorted(set(got) | set(doc.expected)):
            exp, val = doc.expected.get(name), got.get(name)
            if exp is not None and exp == val:
                tp += 1
                continue
            fp += val is not None
            fn += exp is not None
            errors.append({"doc": doc.id, "champ": name, "attendu": exp, "obtenu": val})
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    report = {
        "format": fmt, "documents": len(CORPUS), "champs_attendus": tp + fn,
        "exactitude_type": round(kinds_ok / len(CORPUS), 4),
        "precision_champs": round(precision, 4), "rappel_champs": round(recall, 4), "f1_champs": round(f1, 4),
        "duree_s": round(time.perf_counter() - started, 1),
        "seuils": {"exactitude_type": THRESHOLDS[fmt][0], "f1_champs": THRESHOLDS[fmt][1]},
        "erreurs": errors,
    }
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"doc-eval-{fmt}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return report


def _assert_thresholds(report: dict) -> None:
    kind_min, f1_min = THRESHOLDS[report["format"]]
    summary = {k: report[k] for k in ("exactitude_type", "precision_champs", "rappel_champs", "f1_champs")}
    assert report["exactitude_type"] >= kind_min, (summary, report["erreurs"][:20])
    assert report["f1_champs"] >= f1_min, (summary, report["erreurs"][:20])


def test_corpus_annote_complet():
    assert len(CORPUS) == 42
    assert {d.kind for d in CORPUS} == {"facture", "devis", "bon_de_commande", "dao", "contrat",
                                        "releve_bancaire", "autre"}
    assert sum(len(d.expected) for d in CORPUS) >= 130


@pytest.mark.parametrize("fmt", ["pdf_texte", "docx"])
def test_documents_numeriques(fmt):
    _assert_thresholds(evaluate(fmt))


@pytest.mark.integration
def test_documents_scannes_tesseract_reel():
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract absent (le workflow doc-eval l'installe et refuse tout test ignore)")
    _assert_thresholds(evaluate("scan"))
