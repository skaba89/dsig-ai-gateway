"""V12 sur services réels : réservation concurrente sur Valkey, historique
persisté dans PostgreSQL avec RLS. Nécessite TEST_REDIS_URL et
TEST_OWNER_DATABASE_URL (conteneurs jetables de la CI)."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from gateway.contracts import Principal
from gateway.db import tenant_tx
from gateway.quota import QuotaExceeded
from gateway.quotas import STREAM, PlanBook, ValkeyQuotas
from gateway.quotas.flush import flush
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
REDIS_URL = os.getenv("TEST_REDIS_URL")
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not (REDIS_URL and OWNER_URL):
    pytest.skip("TEST_REDIS_URL / TEST_OWNER_DATABASE_URL absents", allow_module_level=True)

PLANS = {"default_plan": None, "plans": {
    "seven": {"limits": {"requests_per_day": 7, "tokens_per_month": 10_000}, "concurrency": 50,
              "max_document_mib": 1, "job_priority_floor": 0}},
    "assignments": {"q-kora": {"plan": "seven"}, "q-gt": {"plan": "seven"}}}


@pytest.fixture
def r():
    client = Redis.from_url(REDIS_URL)
    client.flushdb()
    yield client
    client.flushdb()


def test_concurrent_reservations_never_exceed_the_limit(r):
    """40 requêtes simultanées pour une limite de 7 : exactement 7 passent."""
    q = ValkeyQuotas(r, PlanBook(PLANS))
    p = Principal(credential_id="c", tenant="q-kora", app="backend")
    ok, refused, barrier = [], [], threading.Barrier(40)

    def worker():
        barrier.wait()

        async def one():
            try:
                async with q.guard(p, "chat", estimate_tokens=10) as res:
                    res.tokens = 4
                ok.append(1)
            except QuotaExceeded as exc:
                refused.append(exc.counter)

        asyncio.run(one())

    threads = [threading.Thread(target=worker) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(ok) == 7 and len(refused) == 33 and set(refused) == {"requests_per_day"}
    view = q.usage(p)
    used = {lim.counter: lim.used for lim in view.limits}
    assert used["requests_per_day"] == 7 and used["tokens_per_month"] == 28 and used["concurrency"] == 0


def test_failed_calls_are_refunded_under_concurrency(r):
    q = ValkeyQuotas(r, PlanBook(PLANS))
    p = Principal(credential_id="c", tenant="q-kora", app="backend")

    outcomes = []

    async def failing():
        try:
            async with q.guard(p, "chat", estimate_tokens=50):
                raise RuntimeError("modèle en panne")
        except RuntimeError:
            outcomes.append("failed_after_reservation")
        except QuotaExceeded:
            # Pendant que 7 réservations sont en vol, les suivantes sont refusées :
            # la limite reste stricte même pour des appels qui vont échouer.
            outcomes.append("refused")

    async def many():
        await asyncio.gather(*(failing() for _ in range(20)))

    asyncio.run(many())
    assert outcomes.count("failed_after_reservation") >= 7 and len(outcomes) == 20
    used = {lim.counter: lim.used for lim in q.usage(p).limits}
    assert used == {"requests_per_day": 0, "rag_queries_per_day": 0, "jobs_per_day": 0,
                    "documents_per_month": 0, "tokens_per_month": 0, "concurrency": 0}


def _alembic(*args):
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *args],  # noqa: S603
                   check=True, env=env, cwd=APP_DIR)


@pytest.fixture(scope="module")
def engines():
    _alembic("downgrade", "base")
    _alembic("upgrade", "head")
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in ("q-kora", "q-gt"):
            c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": slug})
    app = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
    yield owner, app
    app.dispose()
    owner.dispose()


def test_usage_history_flushed_idempotently_with_rls(r, engines):
    owner, app = engines
    q = ValkeyQuotas(r, PlanBook(PLANS))

    # Évènement d'un tenant non provisionné en base : compté dans Valkey, ignoré en base.
    r.xadd(STREAM, {"tenant": "q-unknown", "app": "x1", "kind": "chat", "units": 1, "tokens": 1,
                    "ts": "1800000000.0"})

    async def calls():
        for tenant in ("q-kora", "q-kora", "q-gt", "q-kora"):
            p = Principal(credential_id="c", tenant=tenant, app="backend")
            async with q.guard(p, "chat", estimate_tokens=10) as res:
                res.tokens = 5
                res.meta.update(model="qwen3:0.6b", request_id="req-12345678")

    asyncio.run(calls())
    assert flush(r, app, batch=100) == {"read": 5, "copied": 4, "skipped": 1}
    assert flush(r, app) == {"read": 0, "copied": 0, "skipped": 0}
    # Curseur perdu : le dernier évènement est relu mais pas dupliqué (event_id unique).
    r.delete("usage:flushed")
    assert flush(r, app) == {"read": 1, "copied": 0, "skipped": 0}
    with owner.begin() as c:
        tid = c.execute(text("SELECT id FROM tenants WHERE slug='q-kora'")).scalar_one()
        gid = c.execute(text("SELECT id FROM tenants WHERE slug='q-gt'")).scalar_one()
    with tenant_tx(app, tid) as c:
        rows = c.execute(text("SELECT app, kind, units, tokens, model FROM usage_events")).all()
        assert len(rows) == 3 and all(row.model == "qwen3:0.6b" for row in rows)
    with tenant_tx(app, gid) as c:
        # RLS : le tenant q-gt ne voit que sa propre ligne.
        assert c.execute(text("SELECT count(*) FROM usage_events")).scalar_one() == 1
    with app.begin() as c:
        assert c.execute(text("SELECT count(*) FROM usage_events")).scalar_one() == 0  # sans tenant : rien
