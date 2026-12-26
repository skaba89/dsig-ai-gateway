"""Passerelle et Tesseract réels, PostgreSQL/pgvector et Valkey isolés, Ollama simulé."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from conftest import FakeOllama
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.main import create_app
from gateway.rag.embed import HashingEmbedder
from PIL import Image, ImageDraw, ImageFont
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sdk" / "python"))
from dsig_gateway import GatewayClient  # noqa: E402
from dsig_gateway.integrations import GatewayFeature  # noqa: E402
from dsig_gateway.integrations.guinea_tender import GuineaTenderAI  # noqa: E402
from dsig_gateway.integrations.invoice_review import (  # noqa: E402
    ExpenseRule,
    PostingAccounts,
    approve_posting,
    classify_expense,
    is_duplicate,
    suggest_posting,
)
from dsig_gateway.integrations.kora_finance import KoraFinanceAI  # noqa: E402
from dsig_gateway.integrations.tender_review import TenderEvidence, approve_proposal, compliance_matrix  # noqa: E402

pytestmark = pytest.mark.integration
KEY = "test-connector-" + "x" * 36


def scan(lines, fmt):
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract absent")
    font = ImageFont.truetype("DejaVuSans.ttf" if sys.platform != "win32" else "arial.ttf", 50)
    img = Image.new("RGB", (1700, 100 + 75 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((40, 35 + 75 * i), line, font=font, fill="black")
    out = io.BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


class CitingOllama(FakeOllama):
    def handler(self, request):
        if request.url.path == "/api/chat":
            self.calls.append(json.loads(request.content))
            return httpx.Response(200, json={
                "message": {"content": "Joindre une attestation fiscale à la réponse administrative [1]."},
                "eval_count": 16, "done": True, "prompt_eval_count": 100,
            })
        return super().handler(request)


@pytest.fixture
def rag_backend():
    url = os.getenv("TEST_OWNER_DATABASE_URL")
    if not url:
        pytest.skip("TEST_OWNER_DATABASE_URL absent")
    app_dir = ROOT / "app"
    subprocess.run([sys.executable, "-m", "alembic", "-c", str(app_dir / "alembic.ini"), "upgrade", "head"],
                   check=True, env={**os.environ, "MIGRATION_DATABASE_URL": url}, cwd=app_dir)
    owner = create_engine(url)
    tenant = f"v25-test-{uuid.uuid4().hex[:12]}"
    with owner.begin() as conn:
        conn.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        conn.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": tenant})
    engine = create_engine(make_url(url).set(username="dsig_app", password="test-app-pw"))
    try:
        yield tenant, engine
    finally:
        engine.dispose()
        owner.dispose()


@pytest.fixture
def live_valkey():
    url = os.getenv("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL absent")
    with Redis.from_url(url) as backend:
        assert backend.ping()
        yield backend


def gateway(tmp_path, tenant, scopes, redis=None):
    keys = tmp_path / "connectors.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "connector-test", "tenant": tenant, "app": "adapter-test",
         "scopes": scopes, "sha256": digest(KEY)},
    ]}), encoding="utf-8")
    ollama = CitingOllama()
    app = create_app(Settings(keys_file=keys, min_interval_s=0), httpx.MockTransport(ollama.handler),
                     redis_client=redis)
    # Le moteur est une doublure. Les ressources de la machine ne déterminent pas son résultat.
    app.state.headroom = lambda: 10_000
    return app, ollama


def sdk(app, client):
    return GatewayFeature(app, lambda: GatewayClient("http://testserver", KEY, http_client=client, max_retries=0))


def test_v25_scanned_dao_to_cited_review(tmp_path, monkeypatch, rag_backend):
    tenant, engine = rag_backend
    monkeypatch.setenv("DSIG_AI_GUINEA_TENDER_IA", "1")
    app, ollama = gateway(tmp_path, tenant, ["documents:write", "rag:read", "rag:write"])
    pdf = scan([
        "Plan de réponse administrative",
        "Pièces administratives : Attestation fiscale",
        "Critères d'éligibilité : Agrément professionnel",
        "Exigences techniques : Plan de maintenance",
        "Date limite : 19/12/2026",
    ], "PDF")
    with TestClient(app) as client:
        app.state.db = engine
        app.state.embedder = HashingEmbedder()
        tender = GuineaTenderAI(sdk("guinea-tender-ia", client))
        out = tender.prepare_dao("DAO/2026-25", "dao-scan.pdf", pdf)
        assert out.ok and out.value is not None, out
        dao = out.value
        assert {req.kind for req in dao.requirements} == {"administrative", "eligibility", "technical", "deadline"}
        assert next(req.deadline for req in dao.requirements if req.kind == "deadline") == date(2026, 12, 19)
        result = tender.ask_dao(dao, "Plan de réponse administrative et attestation fiscale")
        assert result.ok and result.value["citations"][0]["document_id"] == dao.document_id, result
        # La compatibilité avec la déduplication V24 exige un lien dossier-document déjà validé.
        assert tender.prepare_dao("DAO/2026-25", "dao-scan.pdf", pdf, previous=dao).ok
        assert tender.prepare_dao(
            "DAO-2026-25", "dao-scan.pdf", pdf, previous=dao,
        ).reason == "index_ownership_unconfirmed"
        matrix = compliance_matrix(dao, {
            req.id: [TenderEvidence(f"synthetic-proof-{i}", 1, req.text)]
            for i, req in enumerate(dao.requirements) if req.kind != "deadline"
        })
        proposal = tender.draft_proposal(matrix, "administrative")
        assert proposal.ok and proposal.value is not None, proposal
        assert proposal.value.citations[0].page == 1
        assert approve_proposal(proposal.value, "verifier-ao-25").reviewer_id == "verifier-ao-25"
        assert "Attestation fiscale" in ollama.calls[-1]["messages"][1]["content"]


def test_v26_scanned_invoice_to_approved_suggestion_with_live_valkey(tmp_path, monkeypatch, live_valkey):
    monkeypatch.setenv("DSIG_AI_KORA_FINANCE", "1")
    tenant = f"v26-test-{uuid.uuid4().hex[:12]}"
    scopes = ["documents:write", "jobs:read", "jobs:write"]
    app, _ = gateway(tmp_path, tenant, scopes, live_valkey)
    png = scan([
        "Fournisseur : Atelier Koba",
        "Numéro de facture : AK-014",
        "Date de facture : 10/12/2026",
        "Objet : Maintenance de véhicules",
        "Total HT : 100 000 GNF",
        "Montant TVA : 18 000 GNF",
        "Total TTC : 118 000 GNF",
        "Net à payer : 118 000 GNF",
    ], "PNG")
    with TestClient(app) as client:
        kora = KoraFinanceAI(sdk("kora-finance", client))
        result = kora.draft_invoice("facture-scan.png", png)
        assert result.ok and result.value is not None, result
        invoice = result.value
        assert invoice.issues == (), invoice
        assert (invoice.supplier, invoice.reference, invoice.issued_on) == (
            "Atelier Koba", "AK-014", date(2026, 12, 10),
        )
        assert invoice.total == Decimal("118000") and invoice.currency == "GNF"
        assert is_duplicate(invoice, [invoice.fingerprint])
        category = classify_expense(invoice, [ExpenseRule("maintenance", "entretien")])
        assert category == "entretien"
        draft = suggest_posting(invoice, category, PostingAccounts("entretien", "fournisseurs", "taxe"), [])
        assert sum(line.debit for line in draft.lines) == sum(line.credit for line in draft.lines)
        assert approve_posting(draft, "comptable-rec", []).draft == draft
        sample = [{"amount": float(i * 5000)} for i in range(25)]
        job = kora.submit_anomaly_scan("synthetic-v26", sample)
        assert job.ok and job.value is not None
        assert kora.submit_anomaly_scan("synthetic-v26", sample).value == job.value
        status = kora.anomaly_result(job.value)
        assert status.ok and status.value["status"] == "queued"
