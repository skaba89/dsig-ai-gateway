"""V24 : recherche hybride, suppression effective et réponses fondées, sur PostgreSQL réel."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import FakeOllama
from fastapi.testclient import TestClient
from gateway import rag
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import OcrPage, OcrResult
from gateway.db import tenant_tx
from gateway.main import create_app
from gateway.rag.embed import HashingEmbedder
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)

KEY_A = "v24-a-" + "a" * 42
KEY_B = "v24-b-" + "b" * 42
DOCS = {
    "v24-a": [("paiement.txt", "Les paiements des fournisseurs sont effectués par virement à 30 jours."),
              ("conges.txt", "Chaque salarié acquiert trente jours de repos annuels.")],
    "v24-b": [("secret-b.txt", "Paiement confidentiel du tenant B : 99 999 999 GNF.")],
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
    ids = {}
    for slug, docs in DOCS.items():
        tid = rag.tenant_uuid(app_engine, slug)
        for name, body in docs:
            res = OcrResult(mime_type="text/plain", pages=[OcrPage(number=1, text=body, method="text_layer")])
            ids[name], _, _ = rag.ingest(app_engine, tid, HashingEmbedder(), res, filename=name,
                                         data=body.encode())
    yield owner, app_engine, ids
    app_engine.dispose()
    owner.dispose()


def test_tsv_column_is_generated_with_french_stemming(engines):
    owner, _, _ = engines
    with owner.begin() as c:
        matches = c.execute(
            text("SELECT c.tsv @@ plainto_tsquery('french', :query) "
                 "FROM document_chunks c JOIN documents d ON d.id = c.document_id "
                 "WHERE d.filename = 'paiement.txt'"),
            {"query": "paiement fournisseur"},
        ).scalar_one()
    assert matches  # les singuliers retrouvent les pluriels du document


def test_hybrid_finds_by_stemmed_keyword_and_stays_isolated(engines):
    _, app_engine, ids = engines
    tid = rag.tenant_uuid(app_engine, "v24-a")
    hits = rag.search(app_engine, tid, HashingEmbedder(), "paiement fournisseur", collection="default",
                      top_k=3, min_score=-1, mode="hybrid")
    assert hits[0].document_id == ids["paiement.txt"]
    assert ids["secret-b.txt"] not in {h.document_id for h in hits}
    # Le plein texte seul retrouve le document même quand l'empreinte lexicale de test ne
    # partage aucun mot exact (racinisation : « paiements » / « paiement »).
    lex = rag.search(app_engine, tid, HashingEmbedder(), "paiement", collection="default",
                     top_k=1, min_score=-1, mode="hybrid")
    assert lex and lex[0].document_id == ids["paiement.txt"]


def test_lexical_query_cannot_inject_tsquery_syntax(engines):
    _, app_engine, _ = engines
    tid = rag.tenant_uuid(app_engine, "v24-a")
    # Opérateurs tsquery et guillemets : ignorés (aucune erreur SQL, aucune fuite).
    hits = rag.search(app_engine, tid, HashingEmbedder(), "'):* & !( paiement | ", collection="default",
                      top_k=3, min_score=-1, mode="hybrid")
    assert all(h.content != DOCS["v24-b"][0][1] for h in hits)


@pytest.fixture
def api(engines, tmp_path):
    _, app_engine, _ = engines
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "ka", "tenant": "v24-a", "app": "app-a", "scopes": ["rag:read", "rag:write"], "sha256": digest(KEY_A)},
        {"id": "kb", "tenant": "v24-b", "app": "app-b", "scopes": ["rag:read", "rag:write"], "sha256": digest(KEY_B)},
    ]}))
    fake = FakeOllama()
    app = create_app(Settings(keys_file=p, min_interval_s=0), httpx.MockTransport(fake.handler))
    with TestClient(app) as c:
        app.state.db = app_engine
        app.state.embedder = HashingEmbedder()
        yield c


def test_delete_is_effective_audited_and_tenant_scoped(engines, api):
    owner, app_engine, ids = engines
    h = {"Authorization": f"Bearer {KEY_B}"}
    # Le tenant B ne peut pas supprimer (ni détecter) un document du tenant A.
    r = api.delete(f"/v1/rag/documents/{ids['conges.txt']}", headers=h)
    assert r.status_code == 404
    assert api.delete("/v1/rag/documents/pas-un-uuid", headers=h).status_code == 404
    r = api.delete(f"/v1/rag/documents/{ids['conges.txt']}", headers={"Authorization": f"Bearer {KEY_A}",
                                                                       "X-Request-ID": "v24-delete-0001"})
    assert r.status_code == 200 and r.json()["deleted_chunks"] == 1
    with owner.begin() as c:
        left = c.execute(text("SELECT count(*) FROM document_chunks WHERE document_id = :d"),
                         {"d": ids["conges.txt"]}).scalar_one()
        row = c.execute(text("SELECT actor, action, detail FROM audit_log WHERE request_id = 'v24-delete-0001'")).one()
    assert left == 0  # vecteurs effectivement supprimés (cascade)
    assert (row.actor, row.action, row.detail["chunks"]) == ("ka", "document.delete", 1)
    # Plus jamais retrouvé, dans aucun mode.
    tid = rag.tenant_uuid(app_engine, "v24-a")
    for mode in ("vector", "hybrid"):
        found = rag.search(app_engine, tid, HashingEmbedder(), "trente jours de repos", collection="default",
                           top_k=5, min_score=-1, mode=mode)
        assert ids["conges.txt"] not in {x.document_id for x in found}
    with tenant_tx(app_engine, tid) as c:
        assert c.execute(text("SELECT count(*) FROM documents WHERE id = :d"), {"d": ids["conges.txt"]}).scalar() == 0


def test_query_reports_ungrounded_answer(api):
    # L'Ollama simulé répond « 4 » sans référence : la réponse ne doit pas être présentée comme vérifiée.
    r = api.post("/v1/rag/query", json={"question": "paiement fournisseur", "mode": "hybrid", "min_score": 0},
                 headers={"Authorization": f"Bearer {KEY_A}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["grounded"] is False and "no_citation" in body["grounding_issues"]
    assert body["citations"] == []
