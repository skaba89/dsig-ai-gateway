"""V27 orchestration against fakeredis, and against Valkey in integration CI."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import fakeredis
import pytest
from gateway.contracts import JobCreate, JobType
from gateway.queue import JobQueue
from gateway.workflows import (
    ApprovalStep,
    Condition,
    JobStep,
    Reviewer,
    RunStatus,
    Source,
    WorkflowBusy,
    WorkflowConflict,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowScope,
)
from pydantic import ValidationError
from redis import Redis
from workflow_fakes import MemoryAudit

REDIS_URL = os.getenv("TEST_REDIS_URL")
BACKENDS = [pytest.param("fakeredis", id="fakeredis")]
if REDIS_URL:
    BACKENDS.append(pytest.param("valkey", id="valkey", marks=pytest.mark.integration))

SCOPE = WorkflowScope(tenant="dsig-ci", app="kora-finance")
FORECAST = JobType.ML_FORECAST
ANOMALY = JobType.ML_ANOMALY
JOB_TYPES = frozenset({FORECAST, ANOMALY})
REQUESTER = "requester"
APPROVERS = {name: Reviewer(tenant=SCOPE.tenant, actor=name, roles=frozenset({"workflow-approver"}))
             for name in ("reviewer", "operator")}


class Clock:
    now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += seconds


@pytest.fixture(params=BACKENDS)
def runtime(request):
    redis = Redis.from_url(REDIS_URL) if request.param == "valkey" else fakeredis.FakeRedis()
    prefix = f"test:v27:{uuid4().hex}:"
    clock = Clock()
    queue = JobQueue(redis, prefix=prefix, lease_ms=2000, backoff_base_ms=1000,
                     clock=lambda: int(clock() * 1000))
    yield WorkflowEngine(queue, allowed_jobs=JOB_TYPES, clock=clock, audit=MemoryAudit()), queue, clock
    keys = list(redis.scan_iter(match=prefix + "*"))
    if keys:
        redis.delete(*keys)
    redis.close()


def start(engine, steps, *, timeout_s=90, inputs=None):
    definition = WorkflowDefinition(id="review-finance", version=1, steps=steps, timeout_s=timeout_s)
    engine.register(SCOPE, definition)
    return engine.start(SCOPE, definition.id, definition.version, trigger="event", trigger_key="event-01",
                        inputs=inputs or {}, requested_by=REQUESTER)


def submit(queue, job_type):
    claim = queue.claim("ml-worker", [job_type])
    assert claim is not None
    return claim


@pytest.mark.parametrize("steps,error", [
    ((ApprovalStep(id="a", after=("b",)), ApprovalStep(id="b", after=("a",))), "cycle"),
    ((ApprovalStep(id="a"), ApprovalStep(id="a")), "duplicate"),
    ((ApprovalStep(id="a", after=("unknown",)),), "invalid dependencies"),
    ((JobStep(id="a", job_type=FORECAST, bindings={"x": Source(step="b")}), ApprovalStep(id="b")),
     "direct dependency"),
    ((JobStep(id="a", job_type=FORECAST, bindings={"x": Source()}, payload={"x": 1}),), "overlaps"),
])
def test_invalid_graph(steps, error):
    with pytest.raises(ValidationError, match=error):
        WorkflowDefinition(id="invalid", version=1, steps=steps)


def test_version_and_event_are_idempotent_and_scoped(runtime):
    engine, _, _ = runtime
    run = start(engine, (ApprovalStep(id="review"),), inputs={"b": True, "a": 5})
    engine.register(SCOPE, run.definition)
    replay = engine.start(SCOPE, run.definition.id, 1, trigger="event", trigger_key="event-01",
                          inputs={"a": 5, "b": True}, requested_by=REQUESTER)
    assert replay == run
    with pytest.raises(WorkflowConflict, match="different inputs"):
        engine.start(SCOPE, run.definition.id, 1, trigger="event", trigger_key="event-01", inputs={},
                     requested_by=REQUESTER)
    with pytest.raises(WorkflowConflict, match="requester"):
        engine.start(SCOPE, run.definition.id, 1, trigger="event", trigger_key="event-01",
                     inputs={"a": 5, "b": True}, requested_by="someone-else")
    with pytest.raises(WorkflowConflict, match="different contents"):
        engine.register(SCOPE, run.definition.model_copy(update={"timeout_s": 10}))
    with pytest.raises(ValueError, match="allowlist"):
        engine.register(SCOPE, WorkflowDefinition(
            id="denied", version=1, steps=(JobStep(id="unsupported", job_type=JobType.VISION),),
        ))
    for unauthorized in (WorkflowScope(tenant="other", app=SCOPE.app),
                         WorkflowScope(tenant=SCOPE.tenant, app="other")):
        assert engine.get(unauthorized, run.id) is None
        with pytest.raises(LookupError):
            engine.advance(unauthorized, run.id)
        with pytest.raises(LookupError):
            engine.review(unauthorized, run.id, "review", reviewer=APPROVERS["operator"], approve=True)


def test_job_results_feed_next_action_only_after_approval(runtime):
    engine, queue, clock = runtime
    run = start(engine, (
        JobStep(id="check", job_type=ANOMALY, bindings={"rows": Source(path=("readings",))}),
        ApprovalStep(id="review", after=("check",)),
        JobStep(id="forecast", job_type=FORECAST, after=("check", "review"),
                when=Condition(source=Source(step="check", path=("valid",)), equals=True),
                bindings={"series": Source(step="check", path=("series",))}),
    ), inputs={"readings": [[20], [30]]})
    assert engine.advance(SCOPE, run.id).status is RunStatus.WAITING_JOB
    check = submit(queue, ANOMALY)
    assert check["payload"] == {"rows": [[20], [30]]}
    assert queue.complete("ml-worker", check["id"], {"valid": True, "series": [20, 30]}) == "ok"

    restarted = WorkflowEngine(queue, allowed_jobs=JOB_TYPES, clock=clock, audit=engine.audit)
    assert restarted.advance(SCOPE, run.id).status is RunStatus.RUNNING
    waiting = restarted.advance(SCOPE, run.id)
    assert waiting.status is RunStatus.WAITING_APPROVAL
    assert restarted.advance(SCOPE, run.id) == waiting
    assert queue.claim("ml-worker", [FORECAST]) is None
    with pytest.raises(WorkflowConflict):
        restarted.review(SCOPE, run.id, "check", reviewer=APPROVERS["reviewer"], approve=True)
    approved = restarted.review(SCOPE, run.id, "review", reviewer=APPROVERS["reviewer"], approve=True)
    assert restarted.review(SCOPE, run.id, "review", reviewer=APPROVERS["reviewer"], approve=True) == approved
    with pytest.raises(WorkflowConflict):
        restarted.review(SCOPE, run.id, "review", reviewer=APPROVERS["reviewer"], approve=False)
    assert restarted.advance(SCOPE, run.id).status is RunStatus.WAITING_JOB
    forecast = submit(queue, FORECAST)
    assert forecast["payload"] == {"series": [20, 30]}
    assert queue.complete("ml-worker", forecast["id"], {"forecast": [40]}) == "ok"
    assert restarted.advance(SCOPE, run.id).status is RunStatus.RUNNING
    complete = restarted.advance(SCOPE, run.id)
    assert complete.status is RunStatus.SUCCEEDED
    assert complete.steps["forecast"].result == {"forecast": [40]}
    assert [(event.step, event.actor) for event in complete.history if event.kind == "approved"] == [
        ("review", "reviewer")
    ]


def test_skipped_approval_does_not_authorize_dependent_action(runtime):
    engine, queue, _ = runtime
    run = start(engine, (
        ApprovalStep(id="review", when=Condition(source=Source(path=("allowed",)), equals=1)),
        JobStep(id="forecast", job_type=FORECAST, after=("review",)),
    ), inputs={"allowed": True})
    for _ in range(3):
        latest = engine.advance(SCOPE, run.id)
    assert latest.status is RunStatus.SUCCEEDED
    assert [event.kind for event in latest.history] == [
        "started", "condition_skipped", "dependency_skipped", "succeeded",
    ]
    assert queue.claim("ml-worker", [FORECAST]) is None


@pytest.mark.parametrize("review", ["reject", "cancel", "expire"])
def test_human_gate_blocks_actions_after_rejection_cancel_or_timeout(runtime, review):
    engine, queue, clock = runtime
    run = start(engine, (
        ApprovalStep(id="review"), JobStep(id="next", job_type=FORECAST, after=("review",)),
    ), timeout_s=3)
    engine.advance(SCOPE, run.id)
    if review == "reject":
        terminal = engine.review(SCOPE, run.id, "review", reviewer=APPROVERS["operator"], approve=False)
        assert terminal.status is RunStatus.REJECTED
        assert engine.review(SCOPE, run.id, "review", reviewer=APPROVERS["operator"], approve=False) == terminal
    elif review == "cancel":
        terminal = engine.cancel(SCOPE, run.id, actor="operator")
        assert terminal.status is RunStatus.CANCELLED
    else:
        clock.advance(3)
        terminal = engine.review(SCOPE, run.id, "review", reviewer=APPROVERS["operator"], approve=True)
        assert terminal.status is RunStatus.FAILED
        assert any(event.kind == "workflow_timeout" for event in terminal.history)
    assert engine.advance(SCOPE, run.id) == terminal
    assert queue.claim("ml-worker", [FORECAST]) is None


def test_interrupted_checkpoint_does_not_resubmit_job(runtime, monkeypatch):
    engine, queue, clock = runtime
    run = start(engine, (JobStep(id="forecast", job_type=FORECAST),))
    save = engine._save

    def expired_lease(*args, **kwargs):
        queue.r.delete(kwargs["keys"][1])
        return save(*args, **kwargs)

    monkeypatch.setattr(engine, "_save", expired_lease)
    with pytest.raises(WorkflowBusy, match="lost"):
        engine.advance(SCOPE, run.id)
    claim = submit(queue, FORECAST)
    assert queue.complete("ml-worker", claim["id"], {"forecast": [20]}) == "ok"
    assert engine.get(SCOPE, run.id).status is RunStatus.RUNNING
    restarted = WorkflowEngine(queue, allowed_jobs=JOB_TYPES, clock=clock, audit=engine.audit)
    replay = restarted.advance(SCOPE, run.id)
    assert replay.steps["forecast"].job_id == claim["id"]
    assert queue.claim("ml-worker", [FORECAST]) is None


def test_concurrent_advances_dispatch_once(runtime, monkeypatch):
    engine, queue, _ = runtime
    run = start(engine, (JobStep(id="forecast", job_type=FORECAST),))
    entering, unblock = Event(), Event()
    original = queue.enqueue

    def blocking_enqueue(*args):
        entering.set()
        assert unblock.wait(5)
        return original(*args)

    monkeypatch.setattr(queue, "enqueue", blocking_enqueue)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(engine.advance, SCOPE, run.id)
        try:
            assert entering.wait(5)
            with pytest.raises(WorkflowBusy):
                engine.advance(SCOPE, run.id)
        finally:
            unblock.set()
        assert first.result(timeout=5).status is RunStatus.WAITING_JOB
    submit(queue, FORECAST)
    assert queue.claim("ml-worker", [FORECAST]) is None


def test_worker_lease_recovery_retries_then_dead_letters(runtime):
    engine, queue, clock = runtime
    run = start(engine, (JobStep(id="forecast", job_type=FORECAST, max_attempts=2),))
    engine.advance(SCOPE, run.id)
    abandoned = submit(queue, FORECAST)
    clock.advance(2)
    assert queue.reap_expired_leases() == 1
    assert engine.advance(SCOPE, run.id).status is RunStatus.WAITING_JOB
    clock.advance(1)
    retry = submit(queue, FORECAST)
    assert retry["id"] == abandoned["id"]
    assert queue.fail("ml-worker", retry["id"], "test failure") == "ok"
    terminal = engine.advance(SCOPE, run.id)
    assert terminal.status is RunStatus.FAILED
    assert queue.r.llen(queue.dlq) == 1
    assert terminal.history[-2].kind == "job_dead_lettered"


def test_run_cancel_and_timeout_leave_a_shared_job_untouched(runtime):
    engine, queue, clock = runtime
    unrelated, _ = queue.enqueue(SCOPE.tenant, JobCreate(type=FORECAST, payload={}))
    run = start(engine, (JobStep(id="forecast", job_type=FORECAST, timeout_s=2),))
    assert engine.advance(SCOPE, run.id).steps["forecast"].job_id == unrelated.id
    cancelled = engine.cancel(SCOPE, run.id, actor="operator")
    assert cancelled.status is RunStatus.CANCELLED
    replay = engine.start(SCOPE, run.definition.id, 1, trigger="schedule", trigger_key="interval", inputs={},
                          requested_by=REQUESTER)
    engine.advance(SCOPE, replay.id)
    clock.advance(2)
    claim = submit(queue, FORECAST)
    assert queue.complete("ml-worker", claim["id"], {"forecast": [50]}) == "ok"
    expired = engine.advance(SCOPE, replay.id)
    assert expired.status is RunStatus.FAILED
    assert expired.history[-2].kind == "job_timeout"


def test_queue_saturation_is_retried_without_advancing_the_run(runtime):
    engine, queue, _ = runtime
    queue.max_active = 1
    queue.enqueue(SCOPE.tenant, JobCreate(type=ANOMALY, payload={}))
    run = start(engine, (JobStep(id="forecast", job_type=FORECAST),))
    assert engine.advance(SCOPE, run.id) == run
    claim = submit(queue, ANOMALY)
    assert queue.complete("ml-worker", claim["id"], {}) == "ok"
    assert engine.advance(SCOPE, run.id).status is RunStatus.WAITING_JOB
