"""Lease recovery against isolated real Valkey, not a model or database substitute."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import anyio
import pytest
from gateway.contracts import Principal
from gateway.quota import QuotaExceeded
from gateway.quotas import STREAM, PlanBook, QuotaUnavailable, ValkeyQuotas
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.retry import Retry
from test_g21_endurance import ValkeyLink

pytestmark = pytest.mark.integration
URL = os.getenv("TEST_REDIS_URL")
if not URL:
    pytest.skip("TEST_REDIS_URL absent", allow_module_level=True)

PLANS = {"default_plan": "test", "plans": {"test": {"limits": {"requests_per_day": 100},
                                                     "concurrency": 5, "max_document_mib": 1,
                                                     "job_priority_floor": 0}}}


def principal() -> Principal:
    return Principal(credential_id="test", tenant=f"recovery-{uuid.uuid4().hex}", app="test")


def client(url: str) -> Redis:
    return Redis.from_url(url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1,
                          retry=Retry(NoBackoff(), 0))


def usage(quotas, p):
    return {limit.counter: limit.used for limit in quotas.usage(p).limits}


def events(redis, p):
    return [(eid, fields) for eid, fields in redis.xrange(STREAM) if fields["tenant"] == p.tenant]


@pytest.fixture
def stack():
    direct, p, other = client(URL), principal(), principal()
    direct.ping()
    try:
        yield direct, p, other
    finally:
        for tenant in (p, other):
            keys = list(direct.scan_iter(match=f"quota:{tenant.tenant}:*"))
            if keys:
                direct.delete(*keys)
            ids = [eid for eid, _ in events(direct, tenant)]
            if ids:
                direct.xdel(STREAM, *ids)
        direct.close()


@pytest.mark.asyncio
async def test_real_tcp_cut_then_recovery_preserves_other_active_lease(stack):
    direct, p, other = stack
    link = ValkeyLink(URL)
    relayed = client(link.url)
    book = PlanBook(PLANS)
    q, worker = ValkeyQuotas(relayed, book), ValkeyQuotas(direct, book)
    try:
        async with worker.guard(p, "chat", estimate_tokens=5) as active:
            async with worker.guard(other, "chat", estimate_tokens=9) as foreign:
                with pytest.raises(QuotaUnavailable):
                    async with q.guard(p, "chat", estimate_tokens=10) as res:
                        res.tokens = 3
                        link.break_link()
                assert usage(worker, p)["concurrency"] == 2
                assert usage(worker, other)["concurrency"] == 1
                link.cut = False
                # Recovery occurs on the same tenant's next operation, not by deleting all leases.
                assert usage(q, p)["concurrency"] == 1
                assert usage(worker, other)["concurrency"] == 1
                assert usage(q, p)["tokens_per_month"] == 8
                assert len(events(direct, p)) == 1
                active.tokens, foreign.tokens = 2, 4
        assert usage(worker, p)["concurrency"] == usage(worker, other)["concurrency"] == 0
        assert usage(worker, p)["tokens_per_month"] == 5
        assert usage(worker, other)["tokens_per_month"] == 4
        assert len(events(direct, p)) == 2
    finally:
        link.break_link()
        link.listener.close()
        relayed.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["commit", "release"])
async def test_lost_settlement_reply_is_idempotent_under_concurrent_retries(stack, monkeypatch, action):
    direct, p, _ = stack
    q = ValkeyQuotas(direct, PlanBook(PLANS))
    original = q._settle

    def lose_reply(*args, **kwargs):
        original(*args, **kwargs)  # real EVAL executed once on Valkey, reply hidden from caller
        raise RedisConnectionError("response lost after apply")

    with monkeypatch.context() as cut:
        cut.setattr(q, "_settle", lose_reply)
        failure = QuotaUnavailable if action == "commit" else RuntimeError
        with pytest.raises(failure):
            async with q.guard(p, "chat", idempotency_key="same", estimate_tokens=10) as res:
                res.tokens = 3
                if action == "release":
                    raise RuntimeError("origin failure")
    [settlement] = [s for s, _ in q._pending.values()]
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(q._adjust, [settlement] * 16))
    with pytest.raises(RedisError, match="conflicting quota settlement"):
        q._adjust(replace(settlement, deltas=tuple()))
    counts = usage(q, p)
    assert counts["concurrency"] == 0
    assert counts["requests_per_day"] == (action == "commit")
    assert counts["tokens_per_month"] == (3 if action == "commit" else 0)
    assert len(events(direct, p)) == (action == "commit")
    assert not q._pending
    idem = f"quota:{p.tenant}:idem:same"
    assert direct.get(idem) == ("confirmed" if action == "commit" else None)


@pytest.mark.asyncio
async def test_ambiguous_reservation_reply_no_work_no_double_refund(stack, monkeypatch):
    direct, p, _ = stack
    q = ValkeyQuotas(direct, PlanBook(PLANS))
    original = q._reserve

    def lose_reply(*args, **kwargs):
        assert original(*args, **kwargs) == 0
        # retry after a lost response must also return success, without a second debit.
        assert original(*args, **kwargs) == 0
        raise RedisConnectionError("response lost after reserve")

    with monkeypatch.context() as cut:
        cut.setattr(q, "_reserve", lose_reply)
        with pytest.raises(QuotaUnavailable):
            async with q.guard(p, "chat", estimate_tokens=10):
                pytest.fail("unknown reservation must not allow work")
    assert usage(q, p)["requests_per_day"] == 0
    assert usage(q, p)["tokens_per_month"] == 0
    assert usage(q, p)["concurrency"] == 0
    assert not events(direct, p)


@pytest.mark.asyncio
async def test_pending_idempotency_is_not_a_free_replay(stack):
    direct, p, _ = stack
    book = PlanBook(PLANS)
    first, second = ValkeyQuotas(direct, book), ValkeyQuotas(direct, book)
    async with first.guard(p, "chat", idempotency_key="lot"):
        with pytest.raises(QuotaExceeded, match="idempotency_in_progress"):
            async with second.guard(p, "chat", idempotency_key="lot"):
                pytest.fail("pending owner must not be bypassed")
    async with second.guard(p, "chat", idempotency_key="lot") as replay:
        assert replay.units == 0
    assert usage(first, p)["requests_per_day"] == 1
    assert len(events(direct, p)) == 1


@pytest.mark.asyncio
async def test_cancelled_work_is_refunded(stack):
    direct, p, _ = stack
    q = ValkeyQuotas(direct, PlanBook(PLANS))

    async def work():
        async with q.guard(p, "chat", estimate_tokens=10):
            await anyio.sleep_forever()

    async with anyio.create_task_group() as group:
        group.start_soon(work)
        with anyio.fail_after(3):
            while usage(q, p)["concurrency"] == 0:
                await anyio.sleep(0.01)
        group.cancel_scope.cancel()
    counts = usage(q, p)
    assert counts["requests_per_day"] == counts["tokens_per_month"] == counts["concurrency"] == 0
    assert not events(direct, p)


def test_killed_worker_expires_only_its_lease(stack):
    direct, p, _ = stack
    # Abrupt process exit, no finally, no in-memory reconciliation record.
    script = """
import asyncio, json, os, sys
from gateway.contracts import Principal
from gateway import quotas
from gateway.quotas import PlanBook, ValkeyQuotas
from redis import Redis
quotas.CONCURRENCY_TTL_S = 3  # isolated test; no modification of the service configuration
async def run():
    q = ValkeyQuotas(Redis.from_url(sys.argv[1]), PlanBook(json.loads(sys.argv[3])))
    async with q.guard(Principal(credential_id='test', tenant=sys.argv[2], app='test'), 'chat'):
        os._exit(0)
asyncio.run(run())
"""
    subprocess.run([sys.executable, "-c", script, URL, p.tenant, json.dumps(PLANS)], check=True,
                   timeout=15, cwd=Path(__file__).resolve().parents[2] / "app")
    worker = ValkeyQuotas(direct, PlanBook(PLANS))
    assert usage(worker, p)["concurrency"] == 1
    assert usage(worker, p)["requests_per_day"] == 1
    deadline = time.monotonic() + 6
    while direct.exists(f"quota:{p.tenant}:leases") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not direct.exists(f"quota:{p.tenant}:leases")  # actual Valkey expiration

    async def next_call():
        async with worker.guard(p, "chat", estimate_tokens=0) as res:
            assert usage(worker, p)["concurrency"] == 1
            res.tokens = 2

    asyncio.run(next_call())
    assert usage(worker, p)["concurrency"] == 0
    assert usage(worker, p)["requests_per_day"] == 2  # conservative accounting for the killed worker
    assert usage(worker, p)["tokens_per_month"] == 2
    assert all(direct.ttl(k) > 0 for k in direct.scan_iter(match=f"quota:{p.tenant}:*"))
    assert len(events(direct, p)) == 1


@pytest.mark.asyncio
async def test_same_idempotency_key_is_independent_across_tenants(stack):
    direct, p, other = stack
    q = ValkeyQuotas(direct, PlanBook(PLANS))
    async with q.guard(p, "chat", idempotency_key="shared", estimate_tokens=10) as first:
        async with q.guard(other, "chat", idempotency_key="shared", estimate_tokens=10) as second:
            assert usage(q, p)["concurrency"] == usage(q, other)["concurrency"] == 1
            first.tokens, second.tokens = 3, 7
    assert usage(q, p)["tokens_per_month"] == 3
    assert usage(q, other)["tokens_per_month"] == 7
    assert usage(q, p)["concurrency"] == usage(q, other)["concurrency"] == 0
    assert len(events(direct, p)) == len(events(direct, other)) == 1
