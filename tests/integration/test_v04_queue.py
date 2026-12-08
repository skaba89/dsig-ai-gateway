"""V04 : file de travaux et cache.

Chaque cas tourne sur fakeredis (unitaire) et, si TEST_REDIS_URL est defini,
sur un vrai Valkey (marque ``integration``, base 15 videe avant chaque test).
"""
from __future__ import annotations

import os
import threading

import fakeredis
import pytest
from gateway.contracts import JobCreate, JobStatus, JobType
from gateway.queue import JobQueue, QueueFull
from gateway.queue.cache import TenantCache
from gateway.worker import HANDLERS, PermanentError, Worker, register
from redis import Redis

REAL = os.getenv("TEST_REDIS_URL")
BACKENDS = [pytest.param("fake", id="fakeredis")]
if REAL:
    BACKENDS.append(pytest.param("real", id="valkey", marks=pytest.mark.integration))


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000_000

    def __call__(self) -> int:
        return self.t

    def advance(self, ms: int) -> None:
        self.t += ms


@pytest.fixture(params=BACKENDS)
def r(request):
    if request.param == "real":
        client = Redis.from_url(REAL)
        client.flushdb()
    else:
        client = fakeredis.FakeRedis()
    yield client
    client.flushdb()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def q(r, clock):
    return JobQueue(r, lease_ms=10_000, max_active_per_tenant=5, backoff_base_ms=1_000, clock=clock)


def job(t=JobType.OCR, **kw):
    return JobCreate(type=t, payload=kw.pop("payload", {"doc": "a"}), **kw)


def test_enqueue_and_claim(q):
    view, created = q.enqueue("kora-finance", job())
    assert created and view.status == JobStatus.QUEUED
    claimed = q.claim("w1", [JobType.OCR])
    assert claimed["id"] == view.id and claimed["payload"] == {"doc": "a"}
    assert q.get("kora-finance", view.id).status == JobStatus.RUNNING
    assert q.claim("w2", [JobType.OCR]) is None


def test_fifo_within_same_millisecond(q):
    ids = [q.enqueue("t-a", job(payload={"n": i}))[0].id for i in range(5)]
    assert [q.claim("w", [JobType.OCR])["id"] for _ in range(5)] == ids


def test_priority_then_fifo(q, clock):
    low, _ = q.enqueue("t-a", job(priority=7, payload={"n": 1}))
    clock.advance(1)
    high, _ = q.enqueue("t-a", job(priority=1, payload={"n": 2}))
    clock.advance(1)
    high2, _ = q.enqueue("t-a", job(priority=1, payload={"n": 3}))
    order = [q.claim("w", [JobType.OCR])["id"] for _ in range(3)]
    assert order == [high.id, high2.id, low.id]


def test_claim_across_types_respects_priority(q, clock):
    a, _ = q.enqueue("t-a", job(JobType.OCR, priority=5))
    b, _ = q.enqueue("t-a", job(JobType.RAG_INGEST, priority=0))
    assert q.claim("w", [JobType.OCR, JobType.RAG_INGEST])["id"] == b.id
    assert q.claim("w", [JobType.RAG_INGEST]) is None  # le type filtre
    assert q.claim("w", [JobType.OCR])["id"] == a.id


def test_idempotency_key(q):
    a, c1 = q.enqueue("t-a", job(idempotency_key="order-123456", payload={"x": 1}))
    b, c2 = q.enqueue("t-a", job(idempotency_key="order-123456", payload={"x": 2}))
    assert c1 and not c2 and a.id == b.id
    other, c3 = q.enqueue("t-b", job(idempotency_key="order-123456"))
    assert c3 and other.id != a.id  # cle scopee par tenant


def test_dedup_same_payload_until_terminal(q):
    a, _ = q.enqueue("t-a", job(payload={"doc": "same"}))
    b, created = q.enqueue("t-a", job(payload={"doc": "same"}))
    assert not created and a.id == b.id
    q.claim("w", [JobType.OCR])
    q.complete("w", a.id, {"ok": True})
    c, created = q.enqueue("t-a", job(payload={"doc": "same"}))
    assert created and c.id != a.id


def test_tenant_isolation(q):
    a, _ = q.enqueue("t-a", job())
    assert q.get("t-b", a.id) is None
    assert q.cancel("t-b", a.id) is None
    assert q.get("t-a", a.id).status == JobStatus.QUEUED
    assert q.get("t-a", "../../etc") is None


def test_retry_with_backoff_then_dlq(q, clock):
    a, _ = q.enqueue("t-a", job(max_attempts=2))
    q.claim("w", [JobType.OCR])
    assert q.fail("w", a.id, "boom") == "ok"
    assert q.get("t-a", a.id).status == JobStatus.FAILED
    assert q.claim("w", [JobType.OCR]) is None  # backoff 1s pas ecoule
    clock.advance(1_001)
    assert q.claim("w", [JobType.OCR])["id"] == a.id
    q.fail("w", a.id, "boom again")
    v = q.get("t-a", a.id)
    assert v.status == JobStatus.DEAD_LETTERED and v.attempts == 2
    assert q.r.lrange(q.dlq, 0, -1) == [a.id.encode()]
    assert q.requeue_dead(a.id)
    assert q.get("t-a", a.id).status == JobStatus.QUEUED and q.r.llen(q.dlq) == 0


def test_permanent_failure_goes_to_dlq_immediately(q):
    a, _ = q.enqueue("t-a", job(max_attempts=5))
    q.claim("w", [JobType.OCR])
    q.fail("w", a.id, "invalid pdf", permanent=True)
    assert q.get("t-a", a.id).status == JobStatus.DEAD_LETTERED


def test_lease_expiry_recovers_lost_worker(q, clock):
    a, _ = q.enqueue("t-a", job(max_attempts=3))
    q.claim("dead-worker", [JobType.OCR])
    clock.advance(10_001)
    assert q.reap_expired_leases() == 1
    assert q.get("t-a", a.id).status == JobStatus.FAILED
    clock.advance(1_001)
    assert q.claim("w2", [JobType.OCR])["id"] == a.id
    # L'ancien worker ne peut plus terminer le job.
    assert q.complete("dead-worker", a.id, {"stale": True}) == "lease"
    assert q.complete("w2", a.id, {"ok": 1}) == "ok"
    assert q.get("t-a", a.id).result == {"ok": 1}


def test_heartbeat_extends_lease(q, clock):
    a, _ = q.enqueue("t-a", job())
    q.claim("w", [JobType.OCR])
    clock.advance(8_000)
    assert q.heartbeat("w", a.id)
    clock.advance(8_000)
    assert q.reap_expired_leases() == 0


def test_cancel_queued_and_running(q):
    a, _ = q.enqueue("t-a", job(payload={"n": 1}))
    assert q.cancel("t-a", a.id).status == JobStatus.CANCELLED
    assert q.claim("w", [JobType.OCR]) is None
    b, _ = q.enqueue("t-a", job(payload={"n": 2}))
    q.claim("w", [JobType.OCR])
    assert q.cancel("t-a", b.id).status == JobStatus.RUNNING  # annulation cooperative
    assert q.heartbeat("w", b.id) is False
    q.complete("w", b.id, {"ignored": True})
    v = q.get("t-a", b.id)
    assert v.status == JobStatus.CANCELLED and v.result is None


def test_terminal_states_are_final(q):
    a, _ = q.enqueue("t-a", job())
    q.claim("w", [JobType.OCR])
    q.complete("w", a.id, {"ok": 1})
    assert q.fail("w", a.id, "late") == "terminal"
    assert q.cancel("t-a", a.id).status == JobStatus.SUCCEEDED


def test_expired_before_start_goes_to_dlq(q, clock):
    a, _ = q.enqueue("t-a", job(ttl_seconds=60))
    clock.advance(61_000)
    assert q.claim("w", [JobType.OCR]) is None
    assert q.get("t-a", a.id).status == JobStatus.DEAD_LETTERED


def test_active_quota_per_tenant(q):
    for i in range(5):
        q.enqueue("t-a", job(payload={"i": i}))
    with pytest.raises(QueueFull):
        q.enqueue("t-a", job(payload={"i": 99}))
    q.enqueue("t-b", job(payload={"i": 99}))  # autre tenant non impacte


def test_concurrent_claims_never_double_deliver(q):
    ids = {q.enqueue("t-a", job(payload={"i": i}))[0].id for i in range(5)}
    got: list[str] = []
    lock = threading.Lock()

    def grab(n):
        while (c := q.claim(f"w{n}", [JobType.OCR])) is not None:
            with lock:
                got.append(c["id"])

    threads = [threading.Thread(target=grab, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == sorted(ids)


# --- worker -----------------------------------------------------------------

@pytest.fixture
def handlers():
    saved = dict(HANDLERS)
    HANDLERS.clear()
    yield HANDLERS
    HANDLERS.clear()
    HANDLERS.update(saved)


def test_worker_runs_handler(q, handlers):
    @register(JobType.OCR)
    def ocr(payload, still_wanted):
        assert still_wanted()
        return {"pages": 1, "echo": payload["doc"]}

    a, _ = q.enqueue("t-a", job())
    w = Worker(q, "w1", mem_probe=lambda: 4096)
    assert w.run_once() == "succeeded"
    assert q.get("t-a", a.id).result == {"pages": 1, "echo": "a"}
    assert w.run_once() == "idle"


def test_worker_unknown_type_dead_letters(q, handlers):
    q.enqueue("t-a", job(JobType.ML_FORECAST))
    assert Worker(q, "w1", mem_probe=lambda: 4096).run_once() == "dead_no_handler"


def test_worker_permanent_and_transient_errors(q, handlers):
    @register(JobType.OCR)
    def ocr(payload, still_wanted):
        if payload.get("bad"):
            raise PermanentError("unsupported file")
        raise RuntimeError("tesseract crashed")

    a, _ = q.enqueue("t-a", job(payload={"bad": True}))
    b, _ = q.enqueue("t-a", job(payload={"bad": False}))
    w = Worker(q, "w1", mem_probe=lambda: 4096)
    assert w.run_once() == "dead_permanent"
    assert w.run_once() == "failed"
    assert q.get("t-a", a.id).status == JobStatus.DEAD_LETTERED
    assert q.get("t-a", b.id).status == JobStatus.FAILED


def test_worker_pauses_on_low_memory(q, handlers):
    q.enqueue("t-a", job())
    w = Worker(q, "w1", min_mem_mib=768, mem_probe=lambda: 200)
    assert w.run_once() == "paused_low_memory"
    assert q.stats()["ready:ocr"] == 1  # rien n'a ete pris


# --- cache ------------------------------------------------------------------

def test_cache_isolated_signed_and_bounded(r):
    c = TenantCache(r, secret=b"s" * 32)
    c.set("t-a", "rag_answer", "question?", {"a": 1}, ttl_s=60)
    assert c.get("t-a", "rag_answer", "question?") == {"a": 1}
    assert c.get("t-b", "rag_answer", "question?") is None
    key = c._key("t-a", "rag_answer", "question?")
    assert "question" not in key  # l'entree n'apparait pas dans la cle
    assert 0 < r.ttl(key) <= 60
    r.set(key, b"forged." + b'{"a": 666}')
    assert c.get("t-a", "rag_answer", "question?") is None
    with pytest.raises(ValueError):
        c.set("t-a", "x", "m", 1, ttl_s=0)
    with pytest.raises(ValueError):
        c.set("t-a", "bad ns*", "m", 1, ttl_s=10)
    assert not c.set("t-a", "big", "m", "x" * 300_000, ttl_s=10)
    c.set("t-a", "ns", "k", 1, ttl_s=10)
    c.set("t-b", "ns", "k", 1, ttl_s=10)
    assert c.purge_tenant("t-a") >= 1 and c.get("t-b", "ns", "k") == 1


def test_cache_rejects_short_secret(r):
    with pytest.raises(ValueError):
        TenantCache(r, secret=b"short")
