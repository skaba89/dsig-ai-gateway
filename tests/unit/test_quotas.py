"""V12 — quotas stricts (fakeredis avec Lua ; le comportement concurrent est
re-testé sur un vrai Valkey dans tests/integration/test_v12_quotas.py)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import anyio
import fakeredis
import pytest
from conftest import FakeOllama, bearer, create_app_with_fake_ollama
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.contracts import Principal
from gateway.quota import QuotaExceeded
from gateway.quotas import (
    CONCURRENCY_TTL_S,
    STREAM,
    PlanBook,
    QuotaUnavailable,
    ValkeyQuotas,
    _period_bounds,
)
from redis.exceptions import ConnectionError as RedisConnectionError

KORA = "kora-" + "k" * 40
KORA_WEB = "korb-" + "w" * 40
GT = "gt-" + "g" * 44

PLANS = {
    "default_plan": None,
    "plans": {
        "tiny": {"limits": {"requests_per_day": 2, "tokens_per_month": 1000, "jobs_per_day": 3,
                            "documents_per_month": 1, "rag_queries_per_day": 1},
                 "concurrency": 1, "max_document_mib": 1, "job_priority_floor": 5},
        "big": {"limits": {"requests_per_day": 100}, "concurrency": 2, "max_document_mib": 10,
                "job_priority_floor": 0},
    },
    "assignments": {
        "kora-finance": {"plan": "tiny", "apps": {"kora-web": {"requests_per_day": 1}}},
        "guinea-tender-ia": {"plan": "big"},
    },
}


@pytest.fixture
def r():
    return fakeredis.FakeRedis()


@pytest.fixture
def api(tmp_path, r):
    plans = tmp_path / "plans.json"
    plans.write_text(json.dumps(PLANS))
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": "k1", "tenant": "kora-finance", "app": "kora-backend",
         "scopes": ["chat", "usage:read", "jobs:write", "documents:write"], "sha256": digest(KORA)},
        {"id": "k2", "tenant": "kora-finance", "app": "kora-web", "scopes": ["chat"], "sha256": digest(KORA_WEB)},
        {"id": "g1", "tenant": "guinea-tender-ia", "app": "gt", "scopes": ["chat", "usage:read"],
         "sha256": digest(GT)},
        {"id": "n1", "tenant": "minefleet-360", "app": "mf", "scopes": ["chat"], "sha256": digest("n" * 48)},
    ]}))
    fake = FakeOllama()
    app = create_app_with_fake_ollama(
        Settings(keys_file=keys, model="qwen3:0.6b", allowed_models=("qwen3:0.6b",),
                 min_interval_s=0, max_wait_s=1, quotas_enabled=True, plans_file=plans),
        fake, redis_client=r,
    )
    with TestClient(app) as c:
        yield c, fake, r


def chat(c, key, prompt="x"):
    return c.post("/v1/chat", json={"prompt": prompt, "max_tokens": 8}, headers=bearer(key))


def used(c, key):
    return {lim["counter"]: lim["used"] for lim in c.get("/v1/usage", headers=bearer(key)).json()["limits"]}


def test_requests_counted_and_strictly_blocked_before_inference(api):
    c, fake, _ = api
    assert chat(c, KORA).status_code == 200
    assert chat(c, KORA).status_code == 200
    r = chat(c, KORA)
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded"
    assert "requests_per_day" in r.json()["error"]["message"]
    assert 0 < int(r.headers["Retry-After"]) <= 86_400
    assert len(fake.calls) == 2  # le 3e appel n'a jamais atteint le modèle


def test_tokens_reserved_then_corrected_to_actual(api):
    c, _, _ = api
    chat(c, KORA, "x" * 30)
    u = used(c, KORA)
    # FakeOllama : 12 tokens de prompt + 1 de réponse = 13, pas l'estimation (11 + 8).
    assert u["tokens_per_month"] == 13 and u["requests_per_day"] == 1 and u["concurrency"] == 0


def test_failure_consumes_nothing(api):
    c, fake, _ = api
    fake.fail = True
    assert chat(c, KORA).status_code == 503
    u = used(c, KORA)
    assert u["requests_per_day"] == 0 and u["tokens_per_month"] == 0 and u["concurrency"] == 0


def test_application_cap_inside_tenant_plan(api):
    c, _, _ = api
    assert chat(c, KORA_WEB).status_code == 200
    r = chat(c, KORA_WEB)
    assert r.status_code == 429  # plafond de l'application kora-web : 1/jour
    assert chat(c, KORA).status_code == 200  # le reste du plan tenant reste disponible


def test_tenants_are_isolated(api):
    c, _, _ = api
    chat(c, KORA)
    chat(c, KORA)
    assert chat(c, GT).status_code == 200
    assert used(c, GT)["requests_per_day"] == 1


def test_unassigned_tenant_without_default_plan_is_refused(api):
    c, fake, _ = api
    r = chat(c, "n" * 48)
    assert r.status_code == 429 and "no_plan" in r.json()["error"]["message"] and not fake.calls


def test_usage_requires_scope_and_never_exposes_another_tenant(api):
    c, _, _ = api
    assert c.get("/v1/usage", headers=bearer(KORA_WEB)).status_code == 403
    body = c.get("/v1/usage", headers=bearer(GT)).json()
    assert body["tenant"] == "guinea-tender-ia" and body["plan"] == "big"


def test_usage_event_has_no_content(api):
    c, _, r = api
    chat(c, KORA, "donnée-confidentielle-123")
    [(_, fields)] = r.xrange(STREAM)
    flat = {k.decode(): v.decode() for k, v in fields.items()}
    assert flat["tenant"] == "kora-finance" and flat["app"] == "kora-backend" and flat["kind"] == "chat"
    assert flat["tokens"] == "13" and flat["model"] == "qwen3:0.6b"
    assert "confidentielle" not in json.dumps(flat)


def test_valkey_down_fails_closed(api):
    c, fake, r = api

    def boom(*a, **k):
        raise RedisConnectionError("down")

    c.app.state.quotas._reserve = boom
    resp = chat(c, KORA)
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "quota_unavailable"
    assert not fake.calls


def test_plan_document_limit_and_job_priority_floor(api):
    c, _, r = api
    big = b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 10)
    resp = c.post("/v1/documents/extract", files={"file": ("a.pdf", big, "application/pdf")},
                  headers=bearer(KORA))
    assert resp.status_code == 413 and resp.json()["error"]["code"] == "plan_document_too_large"


def test_job_idempotent_replay_counts_once_and_priority_clamped(api):
    c, _, _ = api
    body = {"type": "ocr", "payload": {"a": 1}, "priority": 0, "idempotency_key": "facture-0001"}
    first = c.post("/v1/jobs", json=body, headers=bearer(KORA))
    again = c.post("/v1/jobs", json=body, headers=bearer(KORA))
    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json()["priority"] == 5  # plan "tiny" : rien de plus urgent que 5
    assert used(c, KORA)["jobs_per_day"] == 1


def test_planbook_validation():
    with pytest.raises(ValueError, match="plan inconnu"):
        PlanBook({"plans": {}, "assignments": {"a": {"plan": "x"}}})
    with pytest.raises(ValueError, match="compteur inconnu"):
        PlanBook({"plans": {"p": PLANS["plans"]["big"]},
                  "assignments": {"a": {"plan": "p", "apps": {"w": {"bogus": 1}}}}})
    shipped = PlanBook.load(None)
    assert set(shipped.plans) == {"starter", "business", "enterprise"} and shipped.default == "starter"


def test_period_bounds_day_and_month_rollover():
    now = datetime(2026, 12, 31, 23, 59, 0, tzinfo=UTC)
    assert _period_bounds("day", now) == ("20261231", 60)
    assert _period_bounds("month", now) == ("202612", 60)
    assert _period_bounds("month", datetime(2026, 2, 28, 12, tzinfo=UTC))[0] == "202602"


@pytest.mark.asyncio
async def test_concurrency_limit_blocks_parallel_calls(r):
    book = PlanBook(PLANS)
    q = ValkeyQuotas(r, book)
    p = Principal(credential_id="k", tenant="kora-finance", app="kora-backend")
    async with q.guard(p, "chat"):
        with pytest.raises(Exception) as exc:
            async with q.guard(p, "rag_query"):
                pass
        assert getattr(exc.value, "counter", None) == "concurrency"
    assert r.zcard("quota:kora-finance:leases") == 0


# --- G05 : une panne ou une annulation ne retire jamais une place pour de bon -------------

BACKEND = Principal(credential_id="k", tenant="guinea-tender-ia", app="gt")  # plan big : 2 places


def in_flight(q):
    return {lim.counter: lim.used for lim in q.usage(BACKEND).limits}["concurrency"]


@pytest.mark.asyncio
async def test_outage_during_confirmation_is_503_and_the_slot_comes_back(r, monkeypatch):
    now = [datetime(2026, 12, 13, 10, tzinfo=UTC)]
    q = ValkeyQuotas(r, PlanBook(PLANS), clock=lambda: now[0])

    def down(*_):
        raise RedisConnectionError("coupure")

    with monkeypatch.context() as cut:
        cut.setattr(q, "_adjust", down)
        with pytest.raises(QuotaUnavailable):
            async with q.guard(BACKEND, "chat", estimate_tokens=10) as res:
                res.tokens = 3
        with pytest.raises(LookupError):  # l'erreur d'origine n'est pas masquée par celle de Valkey
            async with q.guard(BACKEND, "chat"):
                raise LookupError
        assert in_flight(q) == 2
        with pytest.raises(QuotaExceeded):
            async with q.guard(BACKEND, "chat"):
                pass
    # Après reconnexion, les résultats connus sont rapprochés sans attendre le TTL.
    assert in_flight(q) == 0
    counts = {lim.counter: lim.used for lim in q.usage(BACKEND).limits}
    assert counts["requests_per_day"] == 1 and counts["tokens_per_month"] == 3
    assert r.xlen(STREAM) == 1
    assert not q._pending
    # Un autre appel passe, sans que la reprise ne soit comptée une seconde fois.
    async with q.guard(BACKEND, "chat"):
        assert in_flight(q) == 1
    assert {lim.counter: lim.used for lim in q.usage(BACKEND).limits}["requests_per_day"] == 2


@pytest.mark.asyncio
async def test_activity_does_not_extend_a_lost_slot(r):
    now = [datetime(2026, 12, 13, 10, tzinfo=UTC)]
    q = ValkeyQuotas(r, PlanBook(PLANS), clock=lambda: now[0])
    lost = q.guard(BACKEND, "chat")
    await lost.__aenter__()  # processus tué : jamais refermé
    for _ in range(4):
        now[0] += timedelta(seconds=CONCURRENCY_TTL_S // 3)
        async with q.guard(BACKEND, "chat"):
            pass
    assert in_flight(q) == 0


@pytest.mark.asyncio
async def test_cancelled_call_returns_its_slot_and_its_units(r):
    q = ValkeyQuotas(r, PlanBook(PLANS))

    async def slow():
        async with q.guard(BACKEND, "chat", estimate_tokens=50):
            await anyio.sleep(30)

    async with anyio.create_task_group() as group:
        group.start_soon(slow)
        while not in_flight(q):
            await anyio.sleep(0.01)
        group.cancel_scope.cancel()
    used_now = {lim.counter: lim.used for lim in q.usage(BACKEND).limits}
    assert used_now["concurrency"] == used_now["requests_per_day"] == used_now["tokens_per_month"] == 0


@pytest.mark.asyncio
async def test_unconfirmed_idempotency_key_is_short_lived(r, monkeypatch):
    q = ValkeyQuotas(r, PlanBook(PLANS))
    key = f"quota:{BACKEND.tenant}:idem:lot-1"
    async with q.guard(BACKEND, "chat", idempotency_key="lot-1"):
        assert 0 < r.ttl(key) <= CONCURRENCY_TTL_S
    assert r.ttl(key) > 6 * 86_400
