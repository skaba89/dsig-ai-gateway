"""V21 : documents et audit lus par l'API d'administration sur un vrai PostgreSQL.

Le moteur applicatif est le rôle ``dsig_app`` (NOBYPASSRLS) : l'isolation entre
tenants est prouvée par la RLS, pas seulement par le filtre SQL de la route.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.db import audit, tenant_tx
from gateway.main import create_app
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)

KORA = "adm-kora-" + "k" * 40
GT = "adm-gt-" + "g" * 42
GHOST = "adm-ghost-" + "x" * 40


@pytest.fixture(scope="module")
def engines():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=APP_DIR)
    owner = create_engine(OWNER_URL)
    ids = {}
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in ("adm-kora", "adm-gt"):
            ids[slug] = c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"),
                                  {"s": slug}).scalar_one()
    for n, (slug, tid) in enumerate(ids.items()):
        with tenant_tx(owner, tid) as c:
            c.execute(text("INSERT INTO documents (tenant_id, collection, filename, mime_type, size_bytes, sha256) "
                           "VALUES (:t, 'dao-2026', :f, 'application/pdf', 1234, :h)"),
                      {"t": tid, "f": f"{slug}-secret.pdf", "h": str(n) * 64})
            audit(c, actor=f"{slug}-backend", action="rag.ingest", target=f"{slug}-doc", request_id=f"req-{slug}",
                  detail=json.dumps({"note": f"{slug}-confidential-detail"}))
    app_engine = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
    yield owner, app_engine
    app_engine.dispose()
    owner.dispose()


@pytest.fixture
def client(engines, tmp_path, fake_ollama):
    _, app_engine = engines
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "k", "tenant": "adm-kora", "app": "kora-cockpit", "scopes": ["admin:read"], "sha256": digest(KORA)},
        {"id": "g", "tenant": "adm-gt", "app": "gt-cockpit", "scopes": ["admin:read"], "sha256": digest(GT)},
        {"id": "x", "tenant": "adm-ghost", "app": "ghost", "scopes": ["admin:read"], "sha256": digest(GHOST)},
    ]}))
    app = create_app(Settings(keys_file=keys, min_interval_s=0), httpx.MockTransport(fake_ollama.handler))
    with TestClient(app) as c:
        app.state.db = app_engine
        yield c


def h(key):
    return {"Authorization": f"Bearer {key}"}


def test_documents_are_isolated_per_tenant(client):
    for key, mine, other in ((KORA, "adm-kora", "adm-gt"), (GT, "adm-gt", "adm-kora")):
        r = client.get("/v1/admin/documents", headers=h(key))
        assert r.status_code == 200, r.text
        docs = r.json()["documents"]
        assert [d["filename"] for d in docs] == [f"{mine}-secret.pdf"]
        assert docs[0]["collection"] == "dao-2026" and docs[0]["size_bytes"] == 1234
        assert other not in r.text


def test_audit_is_isolated_and_never_exposes_detail(client):
    r = client.get("/v1/admin/audit", headers=h(KORA))
    assert r.status_code == 200, r.text
    entries = r.json()["entries"]
    assert [(e["actor"], e["action"], e["request_id"]) for e in entries] == \
        [("adm-kora-backend", "rag.ingest", "req-adm-kora")]
    assert "confidential-detail" not in r.text and "adm-gt" not in r.text


def test_rls_alone_blocks_cross_tenant_rows(engines):
    """Seconde barrière : sans filtre SQL, le rôle applicatif ne voit que son tenant."""
    owner, app_engine = engines
    with owner.begin() as c:
        kora = c.execute(text("SELECT id FROM tenants WHERE slug = 'adm-kora'")).scalar_one()
    with tenant_tx(app_engine, kora) as c:
        assert {r.filename for r in c.execute(text("SELECT filename FROM documents"))} == {"adm-kora-secret.pdf"}
        assert {r.actor for r in c.execute(text("SELECT actor FROM audit_log"))} == {"adm-kora-backend"}


def test_unprovisioned_tenant_is_refused(client):
    r = client.get("/v1/admin/documents", headers=h(GHOST))
    assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_not_provisioned"
