"""Cas déterministes V25/V26 et contrat client avec transport HTTP simulé."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from dsig_gateway import GatewayClient  # noqa: E402
from dsig_gateway.integrations import GatewayFeature  # noqa: E402
from dsig_gateway.integrations.guinea_tender import GuineaTenderAI, collection_for, isolated_collection_for  # noqa: E402
from dsig_gateway.integrations.invoice_review import (  # noqa: E402
    ExpenseRule,
    PostingAccounts,
    approve_posting,
    classify_expense,
    extract_invoice,
    is_duplicate,
    suggest_posting,
)
from dsig_gateway.integrations.kora_finance import KoraFinanceAI  # noqa: E402
from dsig_gateway.integrations.tender_review import (  # noqa: E402
    TenderEvidence,
    approve_proposal,
    compliance_matrix,
    extract_requirements,
)

DAO = """Critères d'éligibilité :
- Agrément de construction
Pièce administrative : Attestation fiscale
Exigence technique : Plan de maintenance
Date limite de dépôt : Le 19/12/2026 à 10 h"""
INVOICE = """Fournisseur : Atelier Koba
Numéro de facture : AK-014
Date de facture : 10/12/2026
Objet : Maintenance de véhicules
Total HT : 100 000 GNF
Montant TVA : 18 000 GNF
Total TTC : 118 000 GNF"""


def ocr(text):
    return {"mime_type": "application/pdf", "pages": [{"number": 2, "text": text, "method": "tesseract"}]}


def feature(app, handler):
    return GatewayFeature(app, lambda: GatewayClient(
        "http://gw", "x" * 48, transport=httpx.MockTransport(handler), max_retries=0,
    ))


def test_v25_v26_flags_off_do_not_construct_http_clients(monkeypatch):
    def forbidden():
        pytest.fail("un client ne doit pas être créé")

    monkeypatch.delenv("DSIG_AI_GUINEA_TENDER_IA", raising=False)
    monkeypatch.delenv("DSIG_AI_KORA_FINANCE", raising=False)
    tender = GuineaTenderAI(GatewayFeature("guinea-tender-ia", forbidden))
    kora = KoraFinanceAI(GatewayFeature("kora-finance", forbidden))
    assert tender.prepare_dao("DAO-001", "dao.pdf", b"pdf").reason == "disabled"
    assert kora.draft_invoice("facture.pdf", b"pdf").reason == "disabled"


def test_tender_prepares_reviewable_proposal_and_requires_human(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")
    calls = []

    def respond(request):
        assert request.headers["authorization"] == "Bearer " + "x" * 48
        path = request.url.path
        calls.append(path)
        if path == "/v1/documents/extract":
            return httpx.Response(200, json=ocr(DAO))
        if path == "/v1/rag/documents":
            assert isolated_collection_for("AO-20/16").encode() in request.content
            return httpx.Response(200, json={"document_id": "dao-id", "chunks": 1, "created": True})
        assert path == "/v1/rag/query"
        assert json.loads(request.content)["collection"] == isolated_collection_for("AO-20/16")
        return httpx.Response(200, json={
            "answer": "Fournir une attestation fiscale [1].",
            "citations": [{"document_id": "dao-id", "page": 2, "excerpt": "Pièce administrative : Attestation fiscale",
                           "chunk_id": "chunk-id", "score": 0.9}],
            "insufficient_information": False, "grounded": True, "request_id": "v25-req-1",
        })

    adapter = GuineaTenderAI(feature("guinea-tender-ia", respond))
    prepared = adapter.prepare_dao("AO-20/16", "dao.pdf", b"pdf")
    assert prepared.ok and prepared.value is not None
    dao = prepared.value
    assert [req.kind for req in dao.requirements] == ["eligibility", "administrative", "technical", "deadline"]
    assert dao.requirements[-1].deadline == date(2026, 12, 19)
    assert all(req.page == 2 for req in dao.requirements)
    matrix = compliance_matrix(dao, {})
    assert {row.status for row in matrix.rows} == {"missing_evidence"}
    proposal = adapter.draft_proposal(matrix, "administrative")
    assert proposal.ok and proposal.request_id == "v25-req-1" and proposal.value is not None
    with pytest.raises(ValueError, match="pièces justificatives"):
        approve_proposal(proposal.value, "verifier-1")
    complete = compliance_matrix(dao, {
        row.requirement.id: [TenderEvidence(f"piece-{i}", 1, "Preuve relue par le métier")]
        for i, row in enumerate(matrix.rows)
    })
    assert {row.status for row in complete.rows} == {"pending_validation"}
    proposal = adapter.draft_proposal(complete, "administrative")
    assert proposal.ok and proposal.value is not None
    with pytest.raises(ValueError, match="validateur"):
        approve_proposal(proposal.value, "")
    approved = approve_proposal(proposal.value, "verifier-1")
    assert approved.reviewer_id == "verifier-1"
    assert approved.draft.citations[0].page == 2
    assert calls == ["/v1/documents/extract", "/v1/rag/documents", "/v1/rag/query", "/v1/rag/query"]


def test_tender_preserves_legacy_slug_and_quarantines_cross_collection_dedup(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")
    assert collection_for("AO-20/16") == collection_for("AO-20-16")
    assert isolated_collection_for("AO-20/16") != isolated_collection_for("AO-20-16")
    assert re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", isolated_collection_for("DAO | " + "x" * 200))
    created = iter([True, False, False, False])

    def respond(request):
        if request.url.path == "/v1/documents/extract":
            return httpx.Response(200, json=ocr(DAO))
        assert request.url.path == "/v1/rag/documents"
        return httpx.Response(200, json={"document_id": "dao-id", "chunks": 1, "created": next(created)})

    adapter = GuineaTenderAI(feature("guinea-tender-ia", respond))
    dao = adapter.prepare_dao("AO-20/16", "dao.pdf", b"same").value
    assert dao is not None
    assert adapter.prepare_dao("AO-20/16", "dao.pdf", b"same", previous=dao).ok
    assert adapter.prepare_dao("AO-20-16", "dao.pdf", b"same", previous=dao).reason == "index_ownership_unconfirmed"
    assert adapter.prepare_dao("AO-20/16", "dao.pdf", b"other", previous=dao).reason == "index_ownership_unconfirmed"


@pytest.mark.parametrize(("grounded", "document", "page", "reason"), [
    (None, "dao-id", 2, "unverified_answer"),
    (False, "dao-id", 2, "unverified_answer"),
    (True, "other-dao", 2, "unverified_document_source"),
    (True, "dao-id", None, "unverified_document_source"),
])
def test_tender_withholds_unverified_answer(monkeypatch, grounded, document, page, reason):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")

    def respond(request):
        if request.url.path == "/v1/documents/extract":
            return httpx.Response(200, json=ocr(DAO))
        if request.url.path == "/v1/rag/documents":
            return httpx.Response(200, json={"document_id": "dao-id", "chunks": 1, "created": True})
        return httpx.Response(200, json={
            "answer": "Non vérifié", "grounded": grounded, "insufficient_information": False,
            "citations": [{"document_id": document, "page": page, "excerpt": "source"}],
        })

    adapter = GuineaTenderAI(feature("guinea-tender-ia", respond))
    dao = adapter.prepare_dao("AO-123", "dao.pdf", b"pdf").value
    assert dao is not None
    answer = adapter.ask_dao(dao, "Quelles pièces ?")
    assert (answer.ok, answer.value, answer.reason) == (False, None, reason)


def test_invoice_ocr_review_classification_duplicate_and_approval(monkeypatch):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")

    def respond(request):
        assert request.url.path == "/v1/documents/extract"
        return httpx.Response(200, json=ocr(INVOICE))

    result = KoraFinanceAI(feature("kora-finance", respond)).draft_invoice("facture.pdf", b"invoice")
    assert result.ok and result.value is not None
    invoice = result.value
    assert (invoice.supplier, invoice.reference, invoice.issued_on) == ("Atelier Koba", "AK-014", date(2026, 12, 10))
    assert invoice.total == Decimal("118000") and invoice.currency == "GNF"
    assert invoice.issues == () and {ref.page for ref in invoice.evidence} == {2}
    rule = ExpenseRule("Maintenance", "entretien")
    category = classify_expense(invoice, [rule])
    assert category == "entretien"
    assert classify_expense(invoice, [rule, ExpenseRule("véhicules", "transport")]) is None
    assert classify_expense(invoice, [ExpenseRule("veh", "transport")]) is None
    copy = extract_invoice(ocr(INVOICE.replace("Atelier Koba", "ATELIER  KOBA")), b"other-scan")
    assert is_duplicate(invoice, [copy.fingerprint])
    assert is_duplicate(invoice, [replace(copy.fingerprint, supplier_reference=None, sha256=invoice.sha256)])
    accounts = PostingAccounts("entretien", "fournisseurs", "taxe")
    with pytest.raises(ValueError, match="doublon"):
        suggest_posting(invoice, category, accounts, [copy.fingerprint])
    suggestion = suggest_posting(invoice, category, accounts, [])
    assert [line.debit for line in suggestion.lines] == [Decimal("100000"), Decimal("18000"), Decimal(0)]
    assert suggestion.lines[-1].credit == Decimal("118000")
    with pytest.raises(ValueError, match="validateur"):
        approve_posting(suggestion, "", [])
    with pytest.raises(ValueError, match="doublon"):
        approve_posting(suggestion, "metier-1", [copy.fingerprint])
    with pytest.raises(ValueError, match="modifiée"):
        approve_posting(replace(suggestion, lines=()), "metier-1", [])
    assert approve_posting(suggestion, "metier-1", []).draft == suggestion


@pytest.mark.parametrize(("text", "issue"), [
    (INVOICE.replace("118 000", "119 000"), "inconsistent_total"),
    (INVOICE + "\nTotal TTC : 119 000 GNF", "ambiguous_total"),
    (INVOICE + "\nDevise : EUR", "ambiguous_currency"),
    (INVOICE.replace("118 000", "118,50"), "invalid_total"),
    (INVOICE.replace("118 000 GNF", "118 GNF 000"), "invalid_total"),
    (INVOICE.replace("10/12/2026", "31/02/2026"), "invalid_issued_on"),
    (INVOICE.replace("Montant TVA : 18 000 GNF", ""), "missing_tax"),
])
def test_invalid_or_ambiguous_invoice_cannot_suggest_posting(text, issue):
    draft = extract_invoice(ocr(text), b"invoice")
    assert issue in draft.issues
    with pytest.raises(ValueError):
        suggest_posting(draft, "test", PostingAccounts("depense", "tiers"), [])


def test_invoice_exact_arithmetic_does_not_depend_on_caller_decimal_context():
    text = INVOICE.replace("Total HT : 100 000 GNF", "Total HT : 10.000,01 EUR").replace(
        "Montant TVA : 18 000 GNF", "Montant TVA : 0,09 EUR",
    ).replace("Total TTC : 118 000 GNF", "Total TTC : 10.000,10 EUR")
    with localcontext() as context:
        context.prec = 3
        draft = extract_invoice(ocr(text), b"invoice")
        assert draft.total == Decimal("10000.10") and not draft.issues
        suggestion = suggest_posting(draft, "test", PostingAccounts("depense", "tiers", "taxe"), [])
    assert suggestion.lines[-1].credit == Decimal("10000.10")


# --- Non-régression DAO (relecture a posteriori de #48) -----------------------------

def _reqs(text):
    return [(r.kind, r.text, r.deadline) for r in extract_requirements(ocr(text)["pages"])]


@pytest.mark.parametrize("text", [
    "Date limite de dépôt des offres : 15/01/2027 à 10h00",
    "Date limite de remise des offres : 15/01/2027",
    "DATE LIMITE DE SOUMISSION DES OFFRES : 15/01/2027",
    "Date limite le 15/01/2027 à 10:00",
    "Date limite de dépôt des plis au plus tard le 15/01/2027 à 10:00",
    "Date limite de réception des offres : 15/01/2027",
    "Date limite de dépôt des offres :\n15/01/2027 à 10 heures",
])
def test_dao_deadline_wordings_are_recognized(text):
    deadlines = [r for r in _reqs(text) if r[0] == "deadline"]
    assert len(deadlines) == 1 and deadlines[0][2] == date(2027, 1, 15)


def test_dao_wrapped_bullet_is_joined_and_following_bullets_are_kept():
    text = ("Pièces administratives :\n- Attestation de régularité fiscale en cours\nde validité\n"
            "- Attestation délivrée par la\nDirection Nationale des Impôts\n- Quitus CNSS")
    assert _reqs(text) == [
        ("administrative", "Attestation de régularité fiscale en cours de validité", None),
        ("administrative", "Attestation délivrée par la Direction Nationale des Impôts", None),
        ("administrative", "Quitus CNSS", None),
    ]


def test_dao_section_still_closes_on_paragraph_or_unknown_heading():
    assert _reqs("Pièces administratives :\n- Quitus CNSS\n\nLes offres seront ouvertes en séance publique.\n"
                 "- puce hors section") == [("administrative", "Quitus CNSS", None)]
    assert _reqs("Exigences techniques :\n- Trois références\nCalendrier :\n- visite de site") == [
        ("technical", "Trois références", None)]


def test_dao_without_deadline_is_flagged(monkeypatch):
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")

    def respond(request):
        if request.url.path == "/v1/documents/extract":
            return httpx.Response(200, json=ocr("Pièces administratives :\n- Quitus CNSS"))
        return httpx.Response(200, json={"document_id": "dao-id", "chunks": 1, "created": True})

    prepared = GuineaTenderAI(feature("guinea-tender-ia", respond)).prepare_dao("AO-1", "dao.pdf", b"pdf")
    assert prepared.ok and prepared.value is not None
    assert "no_deadline_found" in prepared.value.warnings


@pytest.mark.parametrize("text", [
    "Date limite de demande d'éclaircissements : 05/01/2027",
    "Date limite de visite de site : 05/01/2027",
    "Date limite des questions le 05/01/2027",
])
def test_dao_other_time_limits_are_not_the_submission_deadline(monkeypatch, text):
    """Une autre date limite n'est jamais prise pour l'échéance de dépôt, et l'absence
    d'échéance de dépôt reste signalée."""
    assert not [r for r in _reqs(text) if r[0] == "deadline"]
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")

    def respond(request):
        if request.url.path == "/v1/documents/extract":
            return httpx.Response(200, json=ocr("Pièces administratives :\n- Quitus CNSS\n" + text))
        return httpx.Response(200, json={"document_id": "dao-id", "chunks": 1, "created": True})

    prepared = GuineaTenderAI(feature("guinea-tender-ia", respond)).prepare_dao("AO-2", "dao.pdf", b"pdf")
    assert prepared.ok and prepared.value is not None
    assert "no_deadline_found" in prepared.value.warnings


# --- Rappel des factures Kora (formes guinéennes usuelles) ------------------------

_HEAD = "Fournisseur : Atelier Koba\nNuméro de facture : AK-014\nDate de facture : 10/12/2026\n"


@pytest.mark.parametrize("text", [
    _HEAD + "Total HT : 100 000 FG\nMontant TVA : 18 000 FG\nTotal TTC : 118 000 FG",
    _HEAD + "Total HT : 100 000,00 GNF\nMontant TVA : 18 000,00 GNF\nTotal TTC : 118 000,00 GNF",
    _HEAD + "Total HT : 100 000 GNF\nTVA 18 % : 18 000 GNF\nTotal TTC : 118 000 GNF",
    _HEAD + "Total HT : 100 000 GNF\nTVA (18%) : 18 000 GNF\nTotal TTC : 118 000 GNF",
    "Fournisseur : Atelier Koba\nFACTURE N° AK-014\nDate : 10/12/2026\n"
    "Total HT : 100 000 GNF\nMontant TVA : 18 000 GNF\nNet à payer : 118 000 GNF",
])
def test_invoice_common_guinean_forms_are_read(text):
    draft = extract_invoice(ocr(text), b"pdf")
    assert draft.issues == ()
    assert (draft.currency, draft.net, draft.tax, draft.total) == ("GNF", 100000, 18000, 118000)
    assert (draft.reference, draft.issued_on) == ("AK-014", date(2026, 12, 10))


@pytest.mark.parametrize("text,issue", [
    (_HEAD + "Total HT : 100 000,50 GNF\nMontant TVA : 18 000 GNF\nTotal TTC : 118 000,50 GNF", "invalid_total"),
    (_HEAD + "Total HT : 100 000 FG\nMontant TVA : 18 000 FG\nTotal TTC : 118 000 EUR", "ambiguous_currency"),
    (_HEAD + "Date : 11/12/2026\nTotal HT : 100 000 GNF\nMontant TVA : 18 000 GNF\nTotal TTC : 118 000 GNF",
     "ambiguous_issued_on"),
])
def test_invoice_recall_never_hides_a_doubt(text, issue):
    """Centimes non nuls en GNF, devises mêlées, deux dates : toujours signalés."""
    assert issue in extract_invoice(ocr(text), b"pdf").issues
