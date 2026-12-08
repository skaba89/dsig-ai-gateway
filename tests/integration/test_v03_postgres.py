"""V03 : migrations, contraintes et isolation multi-tenant sur un vrai PostgreSQL.

Necessite TEST_OWNER_DATABASE_URL (role proprietaire/superutilisateur d'une
base JETABLE). Executes en CI avec le conteneur pgvector/pgvector:1.0.0-pg17.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from gateway.db import audit, lookup_credential, tenant_tx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)


def alembic(*args: str) -> None:
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *args],  # noqa: S603
                   check=True, env=env, cwd=APP_DIR)


@pytest.fixture(scope="module")
def owner():
    alembic("downgrade", "base")
    alembic("upgrade", "head")
    eng = create_engine(OWNER_URL)
    with eng.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def app_engine(owner):
    url = make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw")
    eng = create_engine(url)
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def tenants(owner):
    ids = {}
    with owner.begin() as c:
        for slug in ("kora-finance", "guinea-tender-ia"):
            tid = c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"),
                            {"s": slug}).scalar_one()
            aid = c.execute(text("INSERT INTO applications (tenant_id, slug, name) "
                                 "VALUES (:t, 'backend', 'backend') RETURNING id"), {"t": tid}).scalar_one()
            c.execute(text("INSERT INTO credentials (tenant_id, application_id, key_sha256, scopes) "
                           "VALUES (:t, :a, :h, ARRAY['chat','jobs:write'])"),
                      {"t": tid, "a": aid, "h": hashlib.sha256(slug.encode()).hexdigest()})
            ids[slug] = tid
    for slug, tid in ids.items():
        with tenant_tx(owner, tid) as c:
            c.execute(text("INSERT INTO jobs (tenant_id, type, payload, idempotency_key) "
                           "VALUES (:t, 'ocr', '{\"secret\": \"x\"}', :k)"), {"t": tid, "k": f"idem-{slug}"})
    return ids


def test_migration_roundtrip_is_repeatable(owner):
    alembic("downgrade", "base")
    alembic("upgrade", "head")
    alembic("upgrade", "head")  # idempotent
    with owner.begin() as c:
        assert c.execute(text("SELECT count(*) FROM models")).scalar_one() == 5  # 0001: 4, 0002: +1 (test)
        assert c.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar_one()
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))


def test_app_role_has_no_bypass(owner):
    with owner.begin() as c:
        row = c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname='dsig_app'")).one()
    assert row == (False, False)


def test_tenant_sees_only_own_jobs(app_engine, tenants):
    a, b = tenants["kora-finance"], tenants["guinea-tender-ia"]
    with tenant_tx(app_engine, a) as c:
        rows = c.execute(text("SELECT tenant_id FROM jobs")).scalars().all()
        assert rows and set(rows) == {a}
        # Meme une requete ciblant explicitement B ne renvoie rien.
        assert c.execute(text("SELECT count(*) FROM jobs WHERE tenant_id = :b"), {"b": b}).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 1


def test_no_tenant_context_means_no_rows(app_engine, tenants):
    with app_engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM jobs")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0


def test_cannot_write_into_other_tenant(app_engine, tenants):
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text("INSERT INTO jobs (tenant_id, type) VALUES (:b, 'ocr')"),
                      {"b": tenants["guinea-tender-ia"]})


def test_cannot_move_row_to_other_tenant(app_engine, tenants):
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text("UPDATE jobs SET tenant_id = :b"), {"b": tenants["guinea-tender-ia"]})


def test_update_other_tenant_affects_nothing(app_engine, tenants):
    with tenant_tx(app_engine, tenants["kora-finance"]) as c:
        n = c.execute(text("UPDATE jobs SET status='cancelled' WHERE tenant_id = :b"),
                      {"b": tenants["guinea-tender-ia"]}).rowcount
    assert n == 0


def test_credentials_not_readable_directly(app_engine, tenants):
    with pytest.raises(DBAPIError, match="permission denied"):
        with app_engine.begin() as c:
            c.execute(text("SELECT * FROM credentials"))


def test_auth_lookup_resolves_and_respects_status(app_engine, owner, tenants):
    h = hashlib.sha256(b"kora-finance").hexdigest()
    p = lookup_credential(app_engine, h)
    assert p and p.tenant == "kora-finance" and "jobs:write" in p.scopes
    assert lookup_credential(app_engine, "0" * 64) is None
    with owner.begin() as c:
        c.execute(text("UPDATE tenants SET status='suspended' WHERE slug='kora-finance'"))
    try:
        assert lookup_credential(app_engine, h) is None
    finally:
        with owner.begin() as c:
            c.execute(text("UPDATE tenants SET status='active' WHERE slug='kora-finance'"))


def test_idempotency_key_unique_per_tenant(app_engine, tenants):
    with pytest.raises(DBAPIError, match="unique"):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text("INSERT INTO jobs (tenant_id, type, idempotency_key) VALUES (:t, 'ocr', 'idem-kora-finance')"),
                      {"t": tenants["kora-finance"]})
    # La meme cle est libre pour un autre tenant.
    with tenant_tx(app_engine, tenants["guinea-tender-ia"]) as c:
        c.execute(text("INSERT INTO jobs (tenant_id, type, idempotency_key) VALUES (:t, 'ocr', 'idem-kora-finance')"),
                  {"t": tenants["guinea-tender-ia"]})


@pytest.mark.parametrize("sql", [
    "INSERT INTO jobs (tenant_id, type) VALUES (:t, 'bitcoin_mining')",
    "INSERT INTO jobs (tenant_id, type, priority) VALUES (:t, 'ocr', 42)",
    "INSERT INTO jobs (tenant_id, type, attempts, max_attempts) VALUES (:t, 'ocr', 5, 3)",
    "INSERT INTO documents (tenant_id, filename, mime_type, size_bytes, sha256) VALUES (:t, 'a.pdf', 'x', 0, repeat('a',64))",
    "INSERT INTO documents (tenant_id, filename, mime_type, size_bytes, sha256) VALUES (:t, 'a.pdf', 'x', 10, 'nothex')",
])
def test_check_constraints(app_engine, tenants, sql):
    with pytest.raises(DBAPIError):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text(sql), {"t": tenants["kora-finance"]})


def test_audit_log_append_only(app_engine, owner, tenants):
    with tenant_tx(app_engine, tenants["kora-finance"]) as c:
        audit(c, "cred-test", "job.create", "job:1", "rid-1")
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text("DELETE FROM audit_log"))
    with pytest.raises(DBAPIError, match="append-only"):
        with owner.begin() as c:  # meme le proprietaire ne peut pas reecrire l'audit
            c.execute(text("UPDATE audit_log SET action='x'"))


def test_vector_search_isolated_by_tenant(app_engine, tenants):
    def vec(i: int) -> str:
        v = [0.0] * 384
        v[i] = 1.0
        return "[" + ",".join(map(str, v)) + "]"

    for n, (slug, tid) in enumerate(tenants.items()):
        with tenant_tx(app_engine, tid) as c:
            doc = c.execute(text("INSERT INTO documents (tenant_id, filename, mime_type, size_bytes, sha256) "
                                 "VALUES (:t, 'd.txt', 'text/plain', 5, :h) RETURNING id"),
                            {"t": tid, "h": hashlib.sha256(slug.encode() + b"doc").hexdigest()}).scalar_one()
            c.execute(text("INSERT INTO document_chunks (tenant_id, document_id, ordinal, content, embedding_model, embedding) "
                           "VALUES (:t, :d, 0, :c, 'multilingual-e5-small', CAST(:e AS vector))"),
                      {"t": tid, "d": doc, "c": f"secret de {slug}", "e": vec(n)})
    probe = vec(1)  # le plus proche du document de guinea-tender-ia
    with tenant_tx(app_engine, tenants["kora-finance"]) as c:
        hits = c.execute(text(
            "SELECT content FROM document_chunks WHERE embedding_model='multilingual-e5-small' "
            "ORDER BY embedding::vector(384) <=> CAST(:q AS vector(384)) LIMIT 5"), {"q": probe}).scalars().all()
    assert hits == ["secret de kora-finance"]


def test_chunk_cannot_point_to_other_tenant_document(app_engine, owner, tenants):
    with tenant_tx(owner, tenants["guinea-tender-ia"]) as c:
        other_doc = c.execute(text("SELECT id FROM documents WHERE tenant_id = :o LIMIT 1"), {"o": tenants["guinea-tender-ia"]}).scalar_one()
    with pytest.raises(DBAPIError):
        with tenant_tx(app_engine, tenants["kora-finance"]) as c:
            c.execute(text("INSERT INTO document_chunks (tenant_id, document_id, ordinal, content, embedding_model, embedding) "
                           "VALUES (:t, :d, 9, 'x', 'bge-m3', CAST(:e AS vector))"),
                      {"t": tenants["kora-finance"], "d": other_doc, "e": "[" + ",".join(["0.1"] * 1024) + "]"})


def test_invalid_tenant_id_rejected_client_side(app_engine):
    with pytest.raises(ValueError):
        with tenant_tx(app_engine, "'; DROP TABLE jobs; --"):
            pass


def test_explain_uses_hnsw_index(owner, tenants):
    with tenant_tx(owner, tenants["kora-finance"]) as c:
        c.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(c.execute(text(
            "EXPLAIN SELECT id FROM document_chunks WHERE embedding_model='multilingual-e5-small' "
            "ORDER BY embedding::vector(384) <=> CAST(:q AS vector(384)) LIMIT 3"),
            {"q": "[" + ",".join(["0.1"] * 384) + "]"}).scalars())
    assert "chunks_hnsw_e5_small" in plan, plan


def test_uuid_helper():
    assert uuid.UUID(str(uuid.uuid4()))
