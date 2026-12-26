"""V06 : RAG sur PostgreSQL + pgvector reels (CI). Embedding lexical de test.

Ces tests prouvent la chaine (ingestion, isolation, citations, refus de
repondre sans source). Ils ne qualifient PAS la pertinence semantique de
BGE-M3, ni la qualite des reponses de Qwen3 : le modele de chat est simule.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import V2_KEY, FakeOllama, bearer
from fastapi.testclient import TestClient
from gateway import rag
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import OcrPage, OcrResult
from gateway.main import create_app
from gateway.rag.embed import HashingEmbedder
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)
GT_KEY = "gt-" + "g" * 45

DOCS = {
    "rag-kora": ("facture.txt", "Facture 2026-114 du fournisseur Ciments de Guinee.\n"
                 "Montant total : 48 500 000 GNF, payable a trente jours.\n\n"
                 "Penalites de retard : 1,5 % par mois."),
    "rag-gt": ("appel.txt", "Appel d'offres AO-77 : construction d'un dispensaire a Kindia.\n"
               "Date limite de depot : 15 janvier 2027. Budget confidentiel : 2,1 milliards GNF."),
}


@pytest.fixture(scope="module")
def engines():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=APP_DIR)
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in DOCS:
            c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": slug})
    app_engine = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
    yield owner, app_engine
    app_engine.dispose()
    owner.dispose()


@pytest.fixture(scope="module")
def ingested(engines):
    _, app_engine = engines
    emb = HashingEmbedder()
    ids = {}
    for slug, (name, body) in DOCS.items():
        tid = rag.tenant_uuid(app_engine, slug)
        res = OcrResult(mime_type="text/plain", pages=[OcrPage(number=1, text=body, method="text_layer")])
        ids[slug] = rag.ingest(app_engine, tid, emb, res, filename=name, data=body.encode())
    return ids


def test_ingest_and_dedup(engines, ingested):
    _, app_engine = engines
    doc_id, n, created = ingested["rag-kora"]
    assert created and n >= 1
    tid = rag.tenant_uuid(app_engine, "rag-kora")
    body = DOCS["rag-kora"][1]
    res = OcrResult(mime_type="text/plain", pages=[OcrPage(number=1, text=body, method="text_layer")])
    again = rag.ingest(app_engine, tid, HashingEmbedder(), res, filename="copie.txt", data=body.encode())
    assert again == (doc_id, n, False)


def test_unknown_or_suspended_tenant_has_no_uuid(engines):
    owner, app_engine = engines
    assert rag.tenant_uuid(app_engine, "inconnu") is None
    with owner.begin() as c:
        c.execute(text("UPDATE tenants SET status='suspended' WHERE slug='rag-gt'"))
    try:
        assert rag.tenant_uuid(app_engine, "rag-gt") is None
    finally:
        with owner.begin() as c:
            c.execute(text("UPDATE tenants SET status='active' WHERE slug='rag-gt'"))


def test_search_finds_own_document(engines, ingested):
    _, app_engine = engines
    tid = rag.tenant_uuid(app_engine, "rag-kora")
    hits = rag.search(app_engine, tid, HashingEmbedder(), "Quel est le montant total de la facture ciments ?",
                      collection="default", top_k=4, min_score=0.1)
    assert hits and hits[0].document_id == ingested["rag-kora"][0] and "48 500 000" in hits[0].content


def test_search_never_crosses_tenants(engines, ingested):
    _, app_engine = engines
    tid = rag.tenant_uuid(app_engine, "rag-kora")
    # Question exactement alignee sur le document de l'AUTRE tenant.
    hits = rag.search(app_engine, tid, HashingEmbedder(), DOCS["rag-gt"][1], collection="default",
                      top_k=10, min_score=0.0)
    assert all(h.document_id == ingested["rag-kora"][0] for h in hits)
    assert not any("Kindia" in h.content for h in hits)


def test_other_collection_is_separate(engines, ingested):
    _, app_engine = engines
    tid = rag.tenant_uuid(app_engine, "rag-kora")
    assert rag.search(app_engine, tid, HashingEmbedder(), "facture", collection="rh", top_k=4, min_score=0) == []


class CitingOllama(FakeOllama):
    def handler(self, request):
        if request.url.path == "/api/chat":
            body = json.loads(request.content)
            self.calls.append(body)
            return httpx.Response(200, json={"message": {"content": "Le montant total est 48 500 000 GNF [1]."},
                                             "eval_count": 12, "done": True, "prompt_eval_count": 80})
        return super().handler(request)


@pytest.fixture
def api(engines, ingested, tmp_path):
    _, app_engine = engines
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "k", "tenant": "rag-kora", "app": "kb", "scopes": ["rag:read", "rag:write"], "sha256": digest(V2_KEY)},
        {"id": "g", "tenant": "rag-gt", "app": "gb", "scopes": ["rag:read"], "sha256": digest(GT_KEY)},
    ]}))
    fake = CitingOllama()
    app = create_app(Settings(keys_file=p, min_interval_s=0), httpx.MockTransport(fake.handler))
    # La capacité mémoire de la machine ne contraint pas le moteur simulé.
    app.state.headroom = lambda: 10_000
    with TestClient(app) as c:
        app.state.db = app_engine
        app.state.embedder = HashingEmbedder()
        yield c, fake


def test_api_answer_with_citations(api, ingested):
    c, fake = api
    r = c.post("/v1/rag/query", json={"question": "Quel est le montant total de la facture ?", "min_score": 0.1},
               headers=bearer(V2_KEY))
    assert r.status_code == 200, r.text
    body = r.json()
    assert not body["insufficient_information"]
    assert body["citations"] and body["citations"][0]["document_id"] == ingested["rag-kora"][0]
    assert body["citations"][0]["page"] == 1
    sent = fake.calls[-1]["messages"]
    assert sent[0]["role"] == "system" and "48 500 000" in sent[1]["content"]
    assert "Kindia" not in sent[1]["content"]  # rien de l'autre tenant dans le prompt


def test_api_insufficient_information_does_not_call_model(api):
    c, fake = api
    before = len(fake.calls)
    r = c.post("/v1/rag/query", json={"question": "Combien de vaches a la ferme de Labe ?", "min_score": 0.5},
               headers=bearer(V2_KEY))
    assert r.status_code == 200
    body = r.json()
    assert body["insufficient_information"] and body["citations"] == []
    assert len(fake.calls) == before


def test_api_other_tenant_cannot_retrieve(api):
    c, fake = api
    r = c.post("/v1/rag/query", json={"question": "Quel est le montant total de la facture ciments ?",
                                      "min_score": 0.1}, headers=bearer(GT_KEY))
    body = r.json()
    assert all("48 500 000" not in cit["excerpt"] for cit in body["citations"])


def test_api_ingest_requires_write_scope(api):
    c, _ = api
    r = c.post("/v1/rag/documents", files={"file": ("a.txt", b"texte", "text/plain")}, headers=bearer(GT_KEY))
    assert r.status_code == 403


def test_api_ingest_upload(api):
    c, _ = api
    r = c.post("/v1/rag/documents", files={"file": ("note.txt", b"Note interne sur le stock de gasoil.",
                                                    "text/plain")}, headers=bearer(V2_KEY))
    assert r.status_code == 200, r.text
    assert r.json()["created"] and r.json()["chunks"] == 1
    # V22 : trace d'audit dans la transaction de l'ingestion, sans nom de fichier ni contenu.
    rid = r.headers["X-Request-ID"]
    owner = create_engine(OWNER_URL)
    try:
        with owner.begin() as conn:
            row = conn.execute(text("SELECT actor, action, target, detail FROM audit_log WHERE request_id = :r"),
                               {"r": rid}).one()
    finally:
        owner.dispose()
    assert (row.actor, row.action, row.target) == ("k", "document.ingest", r.json()["document_id"])
    assert row.detail["chunks"] == 1 and row.detail["collection"] == "default"
    assert "note.txt" not in json.dumps(row.detail) and "gasoil" not in json.dumps(row.detail)
