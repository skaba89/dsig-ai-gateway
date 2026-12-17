"""V23 : regles d'intelligence documentaire (sans OCR) et route /v1/documents/analyze."""
from __future__ import annotations

import io
import json

import httpx
import pytest
from conftest import V2_KEY, bearer
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import OcrPage, OcrResult
from gateway.documents import intelligence as intel
from gateway.main import create_app


def result(*pages: str, confidence: float | None = None) -> OcrResult:
    method = "tesseract" if confidence is not None else "text_layer"
    return OcrResult(mime_type="application/pdf", pages=[
        OcrPage(number=i + 1, text=t, method=method, confidence=confidence) for i, t in enumerate(pages)])


def fields(analysis) -> dict[str, str]:
    return {f.name: f.value for f in analysis.fields}


# --- valeurs -------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("1 475 000", ["1475000"]), ("1.475.000", ["1475000"]), ("1 475 000", ["1475000"]),
    ("1 475 000,00", ["1475000"]), ("12,50", ["12.50"]), ("1,234.56", ["1234.56"]),
    ("TVA 18 % 225 000", ["225000"]),  # le taux n'est pas un montant
    ("le 05/12/2026 pour 300 000", ["300000"]),  # la date n'est pas un montant
    ("-100 000", ["-100000"]), ("(18 000)", ["-18000"]), ("\u2212 5 000", ["-5000"]),
    ("N° 2026-0042", []),  # un numero n'est ni un montant ni un montant negatif
])
def test_montants_normalises_en_chaine_decimale(text, expected):
    assert [intel.format_amount(a) for a, _ in intel._amounts(intel.fold(text))] == expected


def test_un_montant_ne_commence_pas_au_milieu_d_un_groupe_de_milliers():
    assert [a for a, _ in intel._amounts("-100 000")] != [0]
    assert [str(a) for a, _ in intel._amounts("118 000 et 2")] == ["118000", "2"]


# Sondes de la revue de #54 : montant faux propose en confiance 90 sans relecture.
@pytest.mark.parametrize("line", [
    "Total TTC 118 000 GNF   page 1 sur 2",
    "Total TTC 118 000 GNF (dont TVA 18 000)",
    "Total TTC : 118 000 GNF - Réf. client 4521",
    "Total TTC (2 articles) 118 000 GNF",
    "Total TTC (voir annexe 3) : 118 000 GNF",
])
def test_le_montant_retenu_est_celui_qui_suit_l_etiquette(line):
    a = intel.analyze(result(f"FACTURE N° F-1\nDate : 01/12/2026\n{line}"))
    assert fields(a)["montant_ttc"] == "118000"


def test_plusieurs_montants_apres_l_etiquette_ambigu_et_signale():
    a = intel.analyze(result("FACTURE N° F-1\nDate : 01/12/2026\nNet à payer 118 000 GNF 95 000 GNF"))
    ttc = next(f for f in a.fields if f.name == "montant_ttc")
    assert ttc.value == "118000" and ttc.confidence == 70
    assert "montant_ambigu:montant_ttc" in a.review_reasons


@pytest.mark.parametrize(("line", "name", "expected"), [
    ("TVA 18 %: 4950 000 GNF", "tva", "4950000"),
    ("Total HT : 3635 000 GNF", "montant_ht", "3635000"),
    ("Total TTC : 62540 000 GNF", "montant_ttc", "62540000"),
    ("Total TTC : 4950 000,50 EUR", "montant_ttc", "4950000.50"),
])
def test_espace_de_milliers_perdu_par_l_ocr_lu_en_entier_et_signale(line, name, expected):
    """Avant : 4950, soit mille fois moins que le montant imprime."""
    a = intel.analyze(result(f"FACTURE N° F-1\nDate : 01/12/2026\n{line}", confidence=90))
    assert fields(a)[name] == expected
    assert f"montant_ambigu:{name}" in a.review_reasons


def test_tva_illisible_ne_reprend_pas_le_total_qui_suit():
    ocr = result("FACTURE N° R-517\nTotal HT : 175 000 GNF\nTVA : O GNF\nTotal TTC : 175 000 GNF",
                 confidence=90)
    assert "tva" not in fields(intel.analyze(ocr))
    ocr.pages[0] = OcrPage.model_validate({**ocr.pages[0].model_dump(), "line_checks": [
        {"line": 3, "primary_confidence": 71, "text": "TVA : 0 GNF", "confidence": 88},
    ]})
    analysis = intel.analyze(ocr)
    tva = next(field for field in analysis.fields if field.name == "tva")
    assert tva.value == "0" and tva.evidence == "TVA : O GNF"
    assert tva.alternate_readings[0].evidence == "TVA : 0 GNF"
    assert set(tva.review_reasons) >= {"montant_lu_en_seconde_lecture", "verification_original_ocr"}


@pytest.mark.parametrize(("line", "location"), [
    ("TVA : O GNF", ("tva", 2)),
    ("Total HT : l EUR", ("montant_ht", 3)),
    ("Total TTC : 0 EUR", None),
    ("TVA : N/A GNF", None),
    ("TVA : O", None),
    ("TVA : O GNF ou EUR", None),
])
def test_recadrage_limite_a_un_glyphe_encadre_par_etiquette_et_devise(line, location):
    assert intel.unreadable_amount_word(line.split()) == location


def test_recadrage_ne_propose_que_la_lecture_numerique_du_moteur():
    ocr = result("FACTURE N° R-733\nTVA : I EUR\nTotal TTC : 125 EUR", confidence=95)
    assert "tva" not in fields(intel.analyze(ocr))
    for text, expected in (("", None), ("I", None), ("7", "7")):
        ocr.pages[0] = OcrPage.model_validate({**ocr.pages[0].model_dump(), "line_checks": [{
            "line": 2, "primary_confidence": 81, "text": "TVA : I EUR", "confidence": 81,
            "amount_word": {"field": "tva", "text": text, "confidence": 87, "box": [40, 30, 55, 60]},
        }]})
        analysis = intel.analyze(ocr)
        tva = next((field for field in analysis.fields if field.name == "tva"), None)
        if expected is None:
            assert tva is None
        else:
            assert (tva.value, tva.method, tva.ocr_confidence, tva.evidence) == (
                expected, "tesseract_numeric_word", 87, "TVA : I EUR",
            )
            assert "verification_original_ocr" in tva.review_reasons


def test_avoir_montants_negatifs_conserves_et_signales():
    a = intel.analyze(result("FACTURE D'AVOIR N° AV-7\nDate : 01/12/2026\nTotal HT -100 000\n"
                             "TVA -18 000\nTotal TTC -118 000 GNF"))
    got = fields(a)
    assert (got["montant_ht"], got["tva"], got["montant_ttc"]) == ("-100000", "-18000", "-118000")
    assert {c.name: c.ok for c in a.checks}["totaux_coherents"] is True
    assert "montant_negatif" in a.review_reasons


def test_virgule_suivie_de_trois_chiffres_signalee():
    a = intel.analyze(result("INVOICE / Facture No 9\nDate : 01/12/2026\nTotal TTC : 1,500 USD"))
    assert fields(a)["montant_ttc"] == "1500"
    assert "montant_ambigu:montant_ttc" in a.review_reasons


def test_dates_numeriques_et_en_lettres_invalides_ecartees():
    assert [d.isoformat() for d in intel._dates("du 05/12/2026 au 2026-12-31, le 1er mars 2027")] == [
        "2026-12-05", "2026-12-31", "2027-03-01"]
    assert intel._dates("le 31/02/2026 ou le 2026-13-01") == []


# --- document hors corpus (redige a part, en euros, avec decimales) ----------------

FACTURE_EUR = """Atlantic Consulting SAS
INVOICE / Facture No 2026/INV-118
Date : 14/11/2026
Échéance : 14/12/2026
Total HT : 1.250,00 EUR
TVA 20 % : 250,00 EUR
Total TTC : 1.500,00 EUR
"""


def test_facture_hors_corpus_en_euros():
    a = intel.analyze(result(FACTURE_EUR))
    assert a.kind == "facture"
    assert fields(a) == {"numero": "2026/INV-118", "date_document": "2026-11-14",
                         "date_echeance": "2026-12-14", "montant_ht": "1250", "tva": "250",
                         "montant_ttc": "1500", "devise": "EUR"}
    assert {c.name: c.ok for c in a.checks} == {"totaux_coherents": True, "taux_tva": True,
                                                "echeance_apres_document": True}
    assert a.review_reasons == []


def test_chaque_champ_porte_sa_page_et_sa_ligne_source():
    a = intel.analyze(result("Entete sans valeur", FACTURE_EUR))
    ttc = next(f for f in a.fields if f.name == "montant_ttc")
    assert ttc.page == 2 and ttc.evidence == "Total TTC : 1.500,00 EUR" and ttc.confidence == 90


def test_totaux_incoherents_signales_pour_relecture():
    a = intel.analyze(result(FACTURE_EUR.replace("Total TTC : 1.500,00", "Total TTC : 1.900,00")))
    assert "controle_echoue:totaux_coherents" in a.review_reasons


def test_champ_obligatoire_manquant_et_ocr_faible_signales():
    a = intel.analyze(result("FACTURE\nNet à payer : 300 000 GNF", confidence=41.0))
    assert a.kind == "facture"
    assert "champ_manquant:numero" in a.review_reasons
    assert "champ_manquant:date_document" in a.review_reasons
    assert "confiance_ocr_faible" in a.review_reasons


def test_document_quelconque_non_classe_et_sans_montant():
    a = intel.analyze(result("Note de service\nLa cantine sera fermee vendredi. Total 3 jours."))
    assert a.kind == "autre" and a.kind_confidence == 0
    assert "type_non_reconnu" in a.review_reasons
    assert not {"montant_ttc", "devise", "numero"} & set(fields(a))


def test_proforma_est_un_devis_pas_une_facture():
    a = intel.analyze(result("FACTURE PRO FORMA N° PF00012\nMontant total : 900 000 GNF"))
    assert a.kind == "devis" and "proforma" in a.signals


def test_telephone_et_identifiants_ne_sont_pas_des_numeros_de_document():
    a = intel.analyze(result("Bon de commande\nTél : 622 45 18 90\nNIF : 123456789A\nCommande n° 4512/2026"))
    got = fields(a)
    assert got["numero"] == "4512/2026" and got["nif"] == "123456789A"


def test_texte_borne():
    a = intel.analyze(result("ligne\n" * (intel.MAX_LINES + 50)))
    assert a.kind == "autre"


# --- route ---------------------------------------------------------------------

def _docx(lines: list[str]) -> bytes:
    import docx

    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


@pytest.fixture
def api(tmp_path, fake_ollama):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "c1", "tenant": "kora-finance", "app": "kb", "scopes": ["documents:write"],
         "sha256": digest(V2_KEY)},
        {"id": "c2", "tenant": "kora-finance", "app": "ro", "scopes": ["chat"],
         "sha256": digest("ro-" + "r" * 44)}]}))
    with TestClient(create_app(Settings(keys_file=p), httpx.MockTransport(fake_ollama.handler))) as c:
        yield c


def test_route_analyse_un_docx_et_renvoie_l_extraction(api, fake_ollama):
    data = _docx(FACTURE_EUR.splitlines())
    r = api.post("/v1/documents/analyze", files={"file": ("f.docx", data, "application/pdf")},
                 headers=bearer(V2_KEY))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "facture"
    assert {f["name"]: f["value"] for f in body["fields"]}["montant_ttc"] == "1500"
    assert "Atlantic Consulting" in body["extraction"]["pages"][0]["text"]
    assert fake_ollama.calls == []  # aucune inference de modele


def test_route_exige_le_scope_documents_write(api):
    r = api.post("/v1/documents/analyze", files={"file": ("a.txt", b"Facture", "text/plain")},
                 headers=bearer("ro-" + "r" * 44))
    assert r.status_code == 403


def test_route_refuse_un_type_non_supporte(api):
    r = api.post("/v1/documents/analyze", files={"file": ("x.exe", b"MZ\x00\x00", "application/pdf")},
                 headers=bearer(V2_KEY))
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_type"
