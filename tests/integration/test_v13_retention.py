"""V13 : rétention et effacement par tenant sur un vrai PostgreSQL."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from gateway.db import tenant_tx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)



def _alembic(*args):
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *args],  # noqa: S603
                   check=True, env=env, cwd=APP_DIR)


@pytest.fixture(scope="module")
def db():
    _alembic("downgrade", "base")
    _alembic("upgrade", "head")
    owner = create_engine(OWNER_URL)
    ids = {}
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in ("r-kora", "r-gt"):
            ids[slug] = c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"),
                                  {"s": slug}).scalar_one()
    for tid in ids.values():
        with tenant_tx(owner, tid) as c:
            for age, sha in ((400, "1"), (5, "2")):
                c.execute(text("INSERT INTO documents (tenant_id, filename, mime_type, size_bytes, sha256, "
                               "created_at) VALUES (:t, 'f.pdf', 'application/pdf', 10, :h, "
                               "now() - make_interval(days => :a))"), {"t": tid, "h": sha * 64, "a": age})
                c.execute(text("INSERT INTO jobs (tenant_id, type, status, updated_at) VALUES "
                               "(:t, 'ocr', 'succeeded', now() - make_interval(days => :a))"), {"t": tid, "a": age})
            c.execute(text("INSERT INTO jobs (tenant_id, type, status, updated_at) VALUES "
                           "(:t, 'ocr', 'queued', now() - interval '400 days')"), {"t": tid})
            c.execute(text("INSERT INTO usage_events (tenant_id, kind, occurred_at) VALUES "
                           "(:t, 'chat', now() - interval '500 days'), (:t, 'chat', now())"), {"t": tid})
    app = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
    yield owner, app, ids
    app.dispose()
    owner.dispose()


def count(engine, tid, table):
    # Filtre explicite : en CI le propriétaire est superutilisateur et la RLS ne le filtre pas.
    with tenant_tx(engine, tid) as c:
        return c.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"),  # noqa: S608 - nom fixe
                         {"t": tid}).scalar_one()


def test_application_role_cannot_purge(db):
    _, app, _ = db
    for sql in ("SELECT * FROM retention_purge(30, 365, 400)", "SELECT * FROM tenant_purge_data('r-kora')"):
        with pytest.raises(DBAPIError, match="permission denied"), app.begin() as c:
            c.execute(text(sql))


def test_minimum_durations_enforced(db):
    owner, _, _ = db
    with pytest.raises(DBAPIError, match="trop courtes"), owner.begin() as c:
        c.execute(text("SELECT * FROM retention_purge(30, 365, 7)"))


def test_retention_purge_removes_only_old_terminal_rows(db):
    owner, _, ids = db
    with owner.begin() as c:
        row = c.execute(text("SELECT * FROM retention_purge(30, 365, 400)")).one()
    assert (row.jobs, row.documents, row.usage_events) == (2, 2, 2)  # 1 de chaque par tenant
    for tid in ids.values():
        assert count(owner, tid, "documents") == 1
        assert count(owner, tid, "jobs") == 2  # récent terminé + ancien non terminé (conservé)
        assert count(owner, tid, "usage_events") == 1
        # V22 : la purge laisse une trace par tenant touché, compteurs sans contenu.
        assert _audit(owner, tid, "retention.purge") == [{"jobs": 1, "documents": 1, "usage_events": 1,
                                                          "days": [30, 365, 400]}]


def _audit(engine, tid, action):
    with tenant_tx(engine, tid) as c:
        return [r.detail for r in c.execute(text(
            "SELECT detail FROM audit_log WHERE tenant_id = :t AND action = :a AND actor = 'exploitation'"),
            {"t": tid, "a": action})]


def test_tenant_erasure_is_scoped_to_one_tenant(db):
    owner, _, ids = db
    with owner.begin() as c:
        row = c.execute(text("SELECT * FROM tenant_purge_data('r-kora')")).one()
    assert (row.jobs, row.documents) == (2, 1)
    assert count(owner, ids["r-kora"], "documents") == 0 and count(owner, ids["r-kora"], "jobs") == 0
    assert count(owner, ids["r-kora"], "usage_events") == 1  # facturation conservée
    assert count(owner, ids["r-gt"], "documents") == 1 and count(owner, ids["r-gt"], "jobs") == 2
    assert _audit(owner, ids["r-kora"], "tenant.erase") == [{"jobs": 2, "documents": 1}]
    assert _audit(owner, ids["r-gt"], "tenant.erase") == []
