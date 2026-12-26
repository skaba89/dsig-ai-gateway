"""Phase 8B.7 security gate: real HTTP boundary, PostgreSQL and Valkey.

Synthetic tenants, credentials and documents only. No running SaaS or real
Ollama instance is contacted. See docs/qualification/PHASE8B7-SECURITY.md.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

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
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
APP_DIR = Path(__file__).resolve().parents[2] / "app"
GSP = "gestion-scolaire-pro"
SCOPES = ["jobs:read", "jobs:write", "rag:read", "rag:write", "quality:read", "quality:submit", "quality:decide"]
CREDENTIALS = {
    "school-a": (0, GSP, SCOPES),
    "school-b": (1, GSP, SCOPES),
    "readonly": (0, GSP, ["jobs:read", "rag:read"]),
    "disabled": (0, GSP, SCOPES),
    "expired": (0, GSP, SCOPES),
    "finance-a": (0, "kora-finance", ["quality:read", "quality:submit"]),
}
MARKERS = ("MARQUEUR_SYNTHETIQUE_ECOLE_ALPHA", "MARQUEUR_SYNTHETIQUE_ECOLE_BETA")


def _isolated_urls():
    owner = os.getenv("TEST_OWNER_DATABASE_URL")
    redis = os.getenv("TEST_REDIS_URL")
    if not owner or not redis:
        if os.getenv("GITHUB_ACTIONS") == "true" or os.getenv("DSIG_PHASE8B_ISOLATED_SERVICES") == "1":
            pytest.fail("Both disposable test services are required")
        pytest.skip("Disposable PostgreSQL and Valkey not configured")
    db, cache = make_url(owner), make_url(redis)
    loopback = {"localhost", "127.0.0.1"}
    # URL query options could redirect the connection to another host or database.
    if not (db.drivername == "postgresql+psycopg" and db.host in loopback
            and db.username == "dsig_owner" and db.password and not db.query
            and cache.drivername == "redis" and cache.host in loopback
            and cache.database == "15" and not cache.query):
        pytest.fail("Only explicit loopback URLs for disposable test services are permitted")
    if os.getenv("GITHUB_ACTIONS") == "true":
        if not (db.database == "dsig_gateway" and db.port == 5432 and cache.port == 6379):
            pytest.fail("Unexpected integration CI service URL")
    else:
        if os.getenv("DSIG_PHASE8B_ISOLATED_SERVICES") != "1":
            pytest.fail("Refusing to run without explicit opt-in to isolated disposable services")
        if not ((db.database or "").startswith("dsig_phase8b_")
                and db.port not in (None, 5432) and cache.port not in (None, 6379)):
            pytest.fail("Use a named phase8b test database and non-default loopback ports")
    return owner, redis


@pytest.fixture(scope="module")
def services():
    owner_url, redis_url = _isolated_urls()
    env = {k: v for k, v in os.environ.items()
           if k != "MIGRATION_DATABASE_URL_FILE" and not k.startswith("PG")}
    env["MIGRATION_DATABASE_URL"] = owner_url
    # This gate never downgrades or flushes shared state; the whole disposable
    # service is removed by its operator after qualification.
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), "upgrade", "head"],
        check=True, env=env, cwd=APP_DIR,
    )
    owner = create_engine(owner_url)
    cache = Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=5)
    app_engine = create_engine(make_url(owner_url).set(username="dsig_app", password="test-app-pw"))
    run = uuid4().hex[:12]
    tenants = (f"phase8b7-a-{run}", f"phase8b7-b-{run}")
    ids = []
    try:
        assert cache.ping()
        with owner.begin() as conn:
            conn.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
            role = conn.execute(text(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname='dsig_app'"
            )).one()
            assert tuple(role) == (False, False)
            for tenant in tenants:
                tid = conn.execute(text(
                    "INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"
                ), {"s": tenant}).scalar_one()
                ids.append(tid)
                for app in (GSP, "kora-finance"):
                    conn.execute(text(
                        "INSERT INTO applications (tenant_id, slug, name) VALUES (:t, :a, :a)"
                    ), {"t": tid, "a": app})
        yield owner, app_engine, cache, tenants, ids
    finally:
        app_engine.dispose()
        owner.dispose()
        cache.close()


class CitingOllama(FakeOllama):
    """Only the model is simulated; capture exact source material sent to it."""

    def handler(self, request):
        if request.url.path == "/api/chat":
            self.calls.append(json.loads(request.content))
            return httpx.Response(200, json={
                "message": {"role": "assistant", "content": "Le document est disponible [1]."},
                "done": True, "prompt_eval_count": 40, "eval_count": 8,
            })
        return super().handler(request)


@pytest.fixture
def api(services, tmp_path):
    _, app_engine, cache, tenants, _ = services
    keys = {name: secrets.token_urlsafe(48) for name in CREDENTIALS}
    credentials, actors = [], []
    for name, (index, app, scopes) in CREDENTIALS.items():
        credential = {
            "id": name, "tenant": tenants[index], "app": app, "scopes": scopes,
            "sha256": digest(keys[name]),
        }
        if name == "disabled":
            credential["disabled"] = True
        if name == "expired":
            credential["expires_at"] = 1
        credentials.append(credential)
        actors.append({
            "tenant": tenants[index], "app": app, "credential_id": name,
            "actor": f"actor-{name}", "approver": name.startswith("school"),
        })
    key_file, actor_file = tmp_path / "keys.json", tmp_path / "actors.json"
    key_file.write_text(json.dumps({"version": 2, "credentials": credentials}), encoding="utf-8")
    actor_file.write_text(json.dumps(actors), encoding="utf-8")
    fake = CitingOllama()
    app = create_app(Settings(
        keys_file=key_file, min_interval_s=0, ollama_url="http://127.0.0.1:1",
        quality_api_enabled=True, quality_access_file=actor_file,
    ), httpx.MockTransport(fake.handler), redis_client=cache)
    app.state.headroom = lambda: 10_000
    with TestClient(app) as client:
        app.state.db = app_engine
        app.state.embedder = HashingEmbedder()

        def headers(name, *, spoof=False):
            result = {"Authorization": f"Bearer {keys[name]}"}
            if spoof:
                result.update({"X-Tenant-ID": tenants[1], "X-Tenant": tenants[1], "X-App": "kora-finance"})
            return result

        yield client, headers, fake


@pytest.fixture
def documents(services):
    _, engine, _, _, ids = services
    # Each test receives new documents and a new collection.
    collection = f"gsp-{uuid4().hex}"
    documents = {}
    for idx, tid in enumerate(ids):
        body = f"Document scolaire synthétique. Attestation de scolarité. Référence {MARKERS[idx]}."
        result = OcrResult(mime_type="text/plain", pages=[
            OcrPage(number=1, text=body, method="text_layer"),
        ])
        document_id, count, created = rag.ingest(
            engine, tid, HashingEmbedder(), result, filename="attestation.txt",
            data=f"{body} {collection}".encode(), collection=collection,
        )
        assert count >= 1 and created
        documents[idx] = document_id
    return collection, documents


def _error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def _job():
    return {"type": "ocr", "payload": {"reference": uuid4().hex}, "idempotency_key": uuid4().hex}


@pytest.mark.parametrize("identity", ["disabled", "expired"])
def test_revoked_credentials_cannot_enqueue(api, identity):
    client, headers, _ = api
    _error(client.post("/v1/jobs", headers=headers(identity), json=_job()), 401, "unauthorized")


def test_missing_key_and_readonly_scope_refuse_write(api):
    client, headers, _ = api
    _error(client.post("/v1/jobs", json=_job()), 401, "unauthorized")
    _error(client.post("/v1/jobs", headers=headers("readonly"), json=_job()), 403, "forbidden")


def test_queue_tenant_cannot_be_substituted_by_headers_or_body(api, services):
    client, headers, _ = api
    _, _, _, tenants, _ = services
    body = _job()
    result = client.post("/v1/jobs", headers=headers("school-a", spoof=True), json=body)
    assert result.status_code == 202
    job = result.json()
    assert job["tenant"] == tenants[0]
    _error(client.post("/v1/jobs", headers=headers("school-a"), json={**body, "tenant": tenants[1]}),
           422, "validation_error")
    # Same key and payload may be safely reused by another school.
    other = client.post("/v1/jobs", headers=headers("school-b"), json=body)
    assert other.status_code == 202 and other.json()["id"] != job["id"]
    replay = client.post("/v1/jobs", headers=headers("school-a"), json=body)
    assert replay.status_code == 200 and replay.json()["id"] == job["id"]
    for owner, target in (("school-a", other.json()), ("school-b", job)):
        path = f"/v1/jobs/{target['id']}"
        _error(client.get(path, headers=headers(owner, spoof=True)), 404, "not_found")
        _error(client.delete(path, headers=headers(owner, spoof=True)), 404, "not_found")
    for identity, own_id in (("school-a", job["id"]), ("school-b", other.json()["id"])):
        path = f"/v1/jobs/{own_id}"
        assert client.get(path, headers=headers(identity)).json()["status"] == "queued"
        assert client.delete(path, headers=headers(identity)).json()["status"] == "cancelled"


def test_concurrent_submissions_with_shared_keys_are_tenant_scoped(api, services):
    client, headers, _ = api
    _, _, _, tenants, _ = services
    bodies = [_job() for _ in range(4)]
    requests = [(who, body) for body in bodies for who in ("school-a", "school-b")]

    def send(item):
        identity, body = item
        return client.post("/v1/jobs", headers=headers(identity, spoof=True), json=body)

    # Distinct idempotency keys per pair, identical within a pair; the
    # concurrency gate is tenant isolation, not same-tenant duplicate races.
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(send, requests))
    assert all(result.status_code == 202 for result in results)
    ids = {result.json()["id"] for result in results}
    assert len(ids) == len(requests)
    for (identity, body), result in zip(requests, results, strict=True):
        job = result.json()
        assert job["tenant"] == tenants[0 if identity == "school-a" else 1]
        replay = send((identity, body))
        assert replay.status_code == 200 and replay.json()["id"] == job["id"]
        assert client.delete(f"/v1/jobs/{job['id']}", headers=headers(identity)).status_code == 200


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
def test_rag_citations_and_model_context_never_cross_schools(api, documents, mode):
    client, headers, fake = api
    collection, ids = documents
    # Both schools have strong matches for the exact same question and collection.
    payload = {"question": "Document scolaire synthétique attestation de scolarité",
               "collection": collection, "mode": mode, "min_score": 0.0}
    for index, who in enumerate(("school-a", "school-b")):
        before = len(fake.calls)
        result = client.post("/v1/rag/query", headers=headers(who, spoof=True), json=payload)
        assert result.status_code == 200, result.text
        assert len(fake.calls) == before + 1
        sent = json.dumps(fake.calls[-1]["messages"], ensure_ascii=False)
        assert MARKERS[index] in sent and MARKERS[1 - index] not in sent
        citations = result.json()["citations"]
        assert citations and {citation["document_id"] for citation in citations} == {ids[index]}
        assert MARKERS[1 - index] not in result.text
        assert result.headers["cache-control"] == "no-store"


def test_rag_forbidden_delete_preserves_the_other_school_document(api, documents, services):
    client, headers, _ = api
    _, ids = documents
    _, app_engine, _, _, tenant_ids = services
    path = f"/v1/rag/documents/{ids[1]}"
    _error(client.delete(path, headers=headers("school-a", spoof=True)), 404, "document_not_found")
    _error(client.delete(path, headers=headers("readonly", spoof=True)), 403, "forbidden")
    with tenant_tx(app_engine, tenant_ids[1]) as conn:
        assert conn.execute(text("SELECT count(*) FROM documents WHERE id=:id"),
                            {"id": ids[1]}).scalar_one() == 1
    assert client.delete(path, headers=headers("school-b")).status_code == 200
    with tenant_tx(app_engine, tenant_ids[1]) as conn:
        assert conn.execute(text("SELECT count(*) FROM documents WHERE id=:id"),
                            {"id": ids[1]}).scalar_one() == 0


def test_rls_tenant_context_does_not_survive_transaction_reuse(documents, services):
    _, ids = documents
    _, engine, _, _, tenant_ids = services
    # Force sequential reuse of one connection (pool of one), not just an
    # independent connection that happens never to have acquired a context.
    one = create_engine(engine.url, pool_size=1, max_overflow=0)
    try:
        for index, tid in enumerate(tenant_ids):
            with tenant_tx(one, tid) as conn:
                rows = conn.execute(text(
                    "SELECT id::text FROM documents WHERE id IN (CAST(:a AS uuid), CAST(:b AS uuid))"
                ), {"a": ids[0], "b": ids[1]}).scalars().all()
                assert rows == [ids[index]]
            with one.begin() as conn:
                assert conn.execute(text("SELECT count(*) FROM documents")).scalar_one() == 0
    finally:
        one.dispose()


def test_gsp_cannot_choose_finance_policy_or_read_finance_dossier(api):
    client, headers, _ = api
    fields = {
        "numero": "FAC-SYNTHETIQUE-GSP7", "date_document": datetime.now(UTC).date().isoformat(),
        "devise": "GNF", "montant_ht": "1250000", "tva": "225000", "montant_ttc": "1475000",
    }
    payload = {
        "reference": uuid4().hex, "version": 1, "policy_id": "kora-finance.invoice",
        "candidates": [{"field": k, "raw": v, "confidence": 95, "origin": "ocr", "page": 1}
                       for k, v in fields.items()],
    }
    path = "/v1/quality/dossiers"
    denied = client.post(path, headers=headers("school-a", spoof=True), json=payload)
    _error(denied, 422, "quality_policy_unavailable")
    accepted = client.post(path, headers=headers("finance-a"), json=payload)
    assert accepted.status_code == 201, accepted.text
    dossier = accepted.json()
    assert client.get(f"{path}/{dossier['id']}", headers=headers("finance-a")).json() == dossier
    for school in ("school-a", "school-b"):
        target = f"{path}/{dossier['id']}"
        _error(client.get(target, headers=headers(school, spoof=True)), 404, "quality_dossier_not_found")
        _error(client.get(f"{target}/history", headers=headers(school, spoof=True)),
               404, "quality_dossier_not_found")
        _error(client.post(f"{target}/decision", headers=headers(school, spoof=True),
                           json={"digest": dossier["digest"], "approve": True}),
               404, "quality_dossier_not_found")
