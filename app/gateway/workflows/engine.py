"""Durable, tenant- and application-scoped orchestration of existing Gateway jobs."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field, JsonValue, StrictBool, TypeAdapter
from redis.exceptions import LockNotOwnedError

from ..contracts import JobCreate, JobStatus, JobType
from ..queue import JobQueue, QueueFull
from .audit import AuditEntry, AuditUnavailable, WorkflowAudit
from .contracts import (
    ApprovalStep,
    Contract,
    Identifier,
    JobStep,
    Reviewer,
    Source,
    Trigger,
    TriggerKey,
    Version,
    WorkflowDefinition,
    WorkflowScope,
)
from .policy import authorize

IDENTIFIER = TypeAdapter(Identifier)
TRIGGER = TypeAdapter(Trigger)
TRIGGER_KEY = TypeAdapter(TriggerKey)
VERSION = TypeAdapter(Version)
APPROVAL = TypeAdapter(StrictBool)
CORRELATION = TypeAdapter(Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")])
JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
MAX_PART_BYTES = 32_768
RETENTION_S = 7 * 86_400

# Fence writes after a runner loses its lease. The queue retains its own idempotency key.
_SAVE = """
if redis.call('GET', KEYS[2]) ~= ARGV[1] or redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return 1
"""

_MISSING = object()


class RunStatus(StrEnum):
    RUNNING = "running"
    WAITING_JOB = "waiting_job"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self in {self.SUCCEEDED, self.FAILED, self.REJECTED, self.CANCELLED}


class StepStatus(StrEnum):
    WAITING = "waiting"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    REJECTED = "rejected"


class StepState(Contract):
    status: StepStatus
    job_id: Identifier | None = None
    expires_at: float | None = None
    result: dict[str, JsonValue] = Field(default_factory=dict)
    reviewer: Identifier | None = None
    on_behalf_of: Identifier | None = None


class Event(Contract):
    at: float
    kind: str
    step: Identifier | None
    actor: Identifier | None


class Run(Contract):
    id: Identifier
    definition: WorkflowDefinition
    trigger: Trigger
    inputs: dict[str, JsonValue]
    requested_by: Identifier
    expires_at: float
    status: RunStatus = RunStatus.RUNNING
    current: Identifier | None = None
    steps: dict[Identifier, StepState] = Field(default_factory=dict)
    history: list[Event] = Field(default_factory=list)


class WorkflowBusy(Exception):
    """Another runner owns the current transition. The caller can retry."""


class WorkflowConflict(Exception):
    """A version, idempotency key or approval conflicts with stored state."""


class WorkflowForbidden(Exception):
    """The approval policy refused the decision. The attempt is durably audited."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _bounded_json(value: Any) -> str:
    encoded = _json(value)
    if len(encoded.encode("utf-8")) > MAX_PART_BYTES:
        raise ValueError("workflow JSON exceeds size limit")
    return encoded


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _value(run: Run, source: Source) -> Any:
    if source.step is None:
        value: Any = run.inputs
    else:
        state = run.steps[source.step]
        if state.status is not StepStatus.SUCCEEDED:
            return _MISSING
        value = state.result
    for key in source.path:
        if not isinstance(value, dict) or key not in value:
            return _MISSING
        value = value[key]
    return value


class WorkflowEngine:
    def __init__(
        self, queue: JobQueue, *, allowed_jobs: frozenset[JobType],
        clock: Callable[[], float] = time.time, audit: WorkflowAudit | None = None,
    ) -> None:
        self.queue = queue
        self.allowed_jobs = allowed_jobs
        self.clock = clock
        # Required for approvals and durable history; without it ``review`` refuses.
        self.audit = audit
        self.redis = queue.r
        self._save = self.redis.register_script(_SAVE)

    def _namespace(self, scope: WorkflowScope) -> str:
        return f"{self.queue.p}workflows:{_fingerprint([scope.tenant, scope.app])}"

    def _definition_key(self, scope: WorkflowScope, workflow_id: str, version: int) -> str:
        return f"{self._namespace(scope)}:definitions:{IDENTIFIER.validate_python(workflow_id)}:{version:d}"

    def _run_key(self, scope: WorkflowScope, run_id: str) -> str:
        return f"{self._namespace(scope)}:runs:{IDENTIFIER.validate_python(run_id)}"

    def register(self, scope: WorkflowScope, definition: WorkflowDefinition) -> None:
        raw = _bounded_json(definition.model_dump(mode="json"))
        definition = WorkflowDefinition.model_validate_json(raw)
        if any(isinstance(s, JobStep) and s.job_type not in self.allowed_jobs for s in definition.steps):
            raise ValueError("workflow references a job type outside the allowlist")
        key = self._definition_key(scope, definition.id, definition.version)
        if not self.redis.set(key, raw, nx=True) and self.redis.get(key) != raw.encode("utf-8"):
            raise WorkflowConflict("workflow version already registered with different contents")

    def start(
        self, scope: WorkflowScope, workflow_id: str, version: int, *,
        trigger: Trigger, trigger_key: str, inputs: dict[str, JsonValue], requested_by: str,
        correlation_id: str | None = None,
    ) -> Run:
        """Create a run once per event, schedule occurrence or manual request.

        ``requested_by`` is the authenticated requester: separation of duties forbids
        them to approve their own run. With an audit trail, the start is durably
        recorded first (inputs as SHA-256 only)."""
        version = VERSION.validate_python(version)
        requested_by = IDENTIFIER.validate_python(requested_by)
        correlation_id = None if correlation_id is None else CORRELATION.validate_python(correlation_id)
        trigger = TRIGGER.validate_python(trigger)
        trigger_key = TRIGGER_KEY.validate_python(trigger_key)
        raw = self.redis.get(self._definition_key(scope, workflow_id, version))
        if raw is None:
            raise LookupError("workflow version not found")
        definition = WorkflowDefinition.model_validate_json(raw)
        inputs = JSON_OBJECT.validate_json(_bounded_json(inputs))
        run_id = _fingerprint([self._namespace(scope), workflow_id, version, trigger, trigger_key])
        run = Run(id=run_id, definition=definition, trigger=trigger, inputs=inputs,
                  requested_by=requested_by, expires_at=self.clock() + definition.timeout_s)
        self._event(run, "started", actor=requested_by)
        if self.audit is not None:
            stored = self.audit.record(scope.tenant, AuditEntry(
                action="workflow.started", actor=requested_by, workflow_id=definition.id,
                workflow_version=definition.version, run_id=run_id, requester=requested_by,
                transition=RunStatus.RUNNING.value, correlation_id=correlation_id,
                extra={"trigger": trigger, "inputs_sha256": _fingerprint(inputs),
                       "expires_at": repr(run.expires_at)},
            ))
            if stored.get("inputs_sha256") != _fingerprint(inputs) or stored.get("requester") != requested_by:
                raise WorkflowConflict("trigger key already used with different inputs or requester")
            # Recreated after a Valkey loss: the original deadline still applies...
            if "expires_at" in stored:
                run.expires_at = float(stored["expires_at"])
            # ...and a durably cancelled run is reborn cancelled, never running.
            cancelled = self.audit.find(scope.tenant, "workflow.cancelled", run_id, "")
            if cancelled is not None:
                self._event(run, "cancelled_restored", None, cancelled["actor"])
                self._finish(run, RunStatus.CANCELLED)
        key = self._run_key(scope, run_id)
        if self.redis.set(key, run.model_dump_json(), nx=True, ex=definition.timeout_s + RETENTION_S):
            return run
        stored = self.get(scope, run_id)
        if stored is None:
            raise WorkflowBusy("workflow expired during replay")
        if _json(stored.inputs) != _json(inputs) or stored.requested_by != requested_by:
            raise WorkflowConflict("trigger key already used with different inputs or requester")
        return stored

    def get(self, scope: WorkflowScope, run_id: str) -> Run | None:
        raw = self.redis.get(self._run_key(scope, run_id))
        return Run.model_validate_json(raw) if raw is not None else None

    def advance(self, scope: WorkflowScope, run_id: str) -> Run:
        """Apply one transition. Call periodically for nonterminal runs."""
        return self._change(scope, run_id, lambda run: self._advance(scope, run))

    def review(
        self, scope: WorkflowScope, run_id: str, step_id: str, *, reviewer: Reviewer, approve: bool,
        reason: str = "", correlation_id: str | None = None,
    ) -> Run:
        """Apply the approval policy, record the decision durably, then update the run.

        Order matters: the PostgreSQL audit row is written before the Valkey state.
        If it cannot be written, ``AuditUnavailable`` is raised and the run is left
        waiting. A refused attempt raises ``WorkflowForbidden`` after being audited.
        If a different decision is already durable for this step (for instance after
        a Valkey loss), that decision is applied and ``WorkflowConflict`` is raised."""
        if self.audit is None:
            raise AuditUnavailable("approvals require a durable audit trail")
        audit = self.audit
        step_id = IDENTIFIER.validate_python(step_id)
        reviewer = Reviewer.model_validate(reviewer)
        approve = APPROVAL.validate_python(approve)
        correlation_id = None if correlation_id is None else CORRELATION.validate_python(correlation_id)
        desired = StepStatus.SUCCEEDED if approve else StepStatus.REJECTED
        refused: list[str] = []
        superseded: list[bool] = []
        cancelled_meanwhile: list[bool] = []

        def transition(run: Run) -> None:
            previous = run.steps.get(step_id)
            if previous and previous.reviewer == reviewer.actor and previous.status is desired:
                return
            if self._expire(run):
                return
            if run.status is not RunStatus.WAITING_APPROVAL or run.current != step_id:
                raise WorkflowConflict("step is not awaiting this decision")
            if self._restore_cancellation(scope, run):
                cancelled_meanwhile.append(True)
                return
            step = next(s for s in run.definition.steps if s.id == step_id)
            if not isinstance(step, ApprovalStep):  # current step in WAITING_APPROVAL is always one
                raise WorkflowConflict("step is not an approval step")
            verdict = authorize(step, scope, run.definition.id, run.requested_by, reviewer, self.clock())
            entry = AuditEntry(
                action="workflow.decision", actor=reviewer.actor, workflow_id=run.definition.id,
                workflow_version=run.definition.version, run_id=run.id, requester=run.requested_by,
                step_id=step_id, approver=reviewer.actor, on_behalf_of=verdict.on_behalf_of,
                decision="approved" if approve else "rejected", code=verdict.code, reason=reason,
                transition=(RunStatus.RUNNING if approve else RunStatus.REJECTED).value,
                correlation_id=correlation_id,
            )
            if not verdict.allowed:
                audit.record(scope.tenant, replace(
                    entry, action="workflow.approval_denied", decision="denied", on_behalf_of=None,
                    transition="unchanged", extra={"attempted": "approve" if approve else "reject"},
                ))
                refused.append(verdict.code)
                return
            stored = audit.record(scope.tenant, entry)
            if stored.get("approver") != reviewer.actor or stored.get("decision") != entry.decision:
                superseded.append(True)
            self._apply_decision(run, step_id, stored)

        run = self._change(scope, run_id, transition)
        if refused:
            raise WorkflowForbidden(refused[0])
        if cancelled_meanwhile:
            raise WorkflowConflict("run is durably cancelled; no decision can be recorded")
        if superseded:
            raise WorkflowConflict("another decision is already durably recorded for this step")
        return run

    def _apply_decision(self, run: Run, step_id: str, stored: dict, *, restored: bool = False) -> None:
        approved = stored["decision"] == "approved"
        run.steps[step_id] = StepState(
            status=StepStatus.SUCCEEDED if approved else StepStatus.REJECTED,
            reviewer=stored["approver"], on_behalf_of=stored.get("on_behalf_of"),
        )
        kind = ("approved" if approved else "rejected") + ("_restored" if restored else "")
        self._event(run, kind, step_id, stored["approver"])
        if approved:
            run.current, run.status = None, RunStatus.RUNNING
        else:
            self._finish(run, RunStatus.REJECTED)

    def _restore_cancellation(self, scope: WorkflowScope, run: Run) -> bool:
        """Apply a durable cancellation the Valkey state missed (interrupted write)."""
        if self.audit is None or run.status.terminal:
            return False
        cancelled = self.audit.find(scope.tenant, "workflow.cancelled", run.id, "")
        if cancelled is None:
            return False
        self._event(run, "cancelled_restored", run.current, cancelled["actor"])
        self._finish(run, RunStatus.CANCELLED)
        return True

    def history(self, scope: WorkflowScope, run_id: str) -> list[dict]:
        """Durable governance history (PostgreSQL), available after Valkey expiry."""
        if self.audit is None:
            raise AuditUnavailable("no durable audit trail configured")
        return self.audit.history(scope.tenant, IDENTIFIER.validate_python(run_id))

    def cancel(
        self, scope: WorkflowScope, run_id: str, *, actor: str, reason: str = "",
        correlation_id: str | None = None,
    ) -> Run:
        """Cancel durably (audit first), like a decision. Requires the audit trail."""
        if self.audit is None:
            raise AuditUnavailable("cancellations require a durable audit trail")
        audit = self.audit
        actor = IDENTIFIER.validate_python(actor)
        correlation_id = None if correlation_id is None else CORRELATION.validate_python(correlation_id)

        def transition(run: Run) -> None:
            if not self._expire(run) and not run.status.terminal:
                audit.record(scope.tenant, AuditEntry(
                    action="workflow.cancelled", actor=actor, workflow_id=run.definition.id,
                    workflow_version=run.definition.version, run_id=run.id, requester=run.requested_by,
                    reason=reason, transition=RunStatus.CANCELLED.value, correlation_id=correlation_id,
                ))
                self._event(run, "cancel_requested", run.current, actor)
                self._finish(run, RunStatus.CANCELLED)

        return self._change(scope, run_id, transition)

    def _change(self, scope: WorkflowScope, run_id: str, transition: Callable[[Run], None]) -> Run:
        key = self._run_key(scope, run_id)
        lock_key = key + ":lease"
        lock = self.redis.lock(lock_key, timeout=30)
        if not lock.acquire(blocking=False):
            raise WorkflowBusy("workflow is being advanced")
        try:
            run = self.get(scope, run_id)
            if run is None:
                raise LookupError("workflow run not found")
            event_count = len(run.history)
            transition(run)
            if len(run.history) != event_count and not self._save(
                keys=[key, lock_key], args=[lock.local.token, run.model_dump_json()],
            ):
                raise WorkflowBusy("workflow lost its transition lease")
            return run
        finally:
            with suppress(LockNotOwnedError):
                lock.release()

    def _event(self, run: Run, kind: str, step: str | None = None, actor: str | None = None) -> None:
        run.history.append(Event(at=self.clock(), kind=kind, step=step, actor=actor))

    def _finish(self, run: Run, status: RunStatus) -> None:
        self._event(run, status.value, run.current)
        run.status, run.current = status, None

    def _fail(self, run: Run, reason: str) -> None:
        self._event(run, reason, run.current)
        self._finish(run, RunStatus.FAILED)

    def _expire(self, run: Run) -> bool:
        if not run.status.terminal and self.clock() >= run.expires_at:
            self._fail(run, "workflow_timeout")
            return True
        return False

    def _advance(self, scope: WorkflowScope, run: Run) -> None:
        if run.status.terminal or self._expire(run) or self._restore_cancellation(scope, run):
            return
        if run.status is RunStatus.WAITING_APPROVAL:
            return
        if run.status is RunStatus.WAITING_JOB:
            self._observe_job(scope, run)
            return
        step = next(
            (s for s in run.definition.steps if s.id not in run.steps and set(s.after) <= run.steps.keys()),
            None,
        )
        if step is None:
            self._finish(run, RunStatus.SUCCEEDED)
            return
        if any(run.steps[dependency].status is StepStatus.SKIPPED for dependency in step.after):
            run.steps[step.id] = StepState(status=StepStatus.SKIPPED)
            self._event(run, "dependency_skipped", step.id)
            return
        if step.when:
            value = _value(run, step.when.source)
            if value is _MISSING or _json(value) != _json(step.when.equals):
                run.steps[step.id] = StepState(status=StepStatus.SKIPPED)
                self._event(run, "condition_skipped", step.id)
                return
        if isinstance(step, ApprovalStep):
            run.current, run.status = step.id, RunStatus.WAITING_APPROVAL
            stored = None if self.audit is None else self.audit.find(
                scope.tenant, "workflow.decision", run.id, step.id)
            if stored is not None:
                # The run was recreated after a Valkey loss: the durable decision is
                # authoritative and is never asked again.
                self._apply_decision(run, step.id, stored, restored=True)
                return
            run.steps[step.id] = StepState(status=StepStatus.WAITING)
            self._event(run, "approval_requested", step.id)
            return
        self._submit_job(scope, run, step)

    def _submit_job(self, scope: WorkflowScope, run: Run, step: JobStep) -> None:
        run.current = step.id
        if step.job_type not in self.allowed_jobs:
            self._fail(run, "job_type_disabled")
            return
        payload = dict(step.payload)
        for key, source in step.bindings.items():
            value = _value(run, source)
            if value is _MISSING:
                self._fail(run, "missing_job_input")
                return
            payload[key] = value
        try:
            _bounded_json(payload)
        except ValueError:
            self._fail(run, "oversized_job_input")
            return
        try:
            job, _ = self.queue.enqueue(scope.tenant, JobCreate(
                type=step.job_type, payload=payload, priority=step.priority, max_attempts=step.max_attempts,
                ttl_seconds=max(60, run.definition.timeout_s),
                idempotency_key=_fingerprint(["workflow", run.id, step.id]),
            ))
        except QueueFull:
            run.current = None
            return
        run.steps[step.id] = StepState(
            status=StepStatus.WAITING, job_id=job.id, expires_at=self.clock() + step.timeout_s,
        )
        run.status = RunStatus.WAITING_JOB
        self._event(run, "job_submitted", step.id)

    def _observe_job(self, scope: WorkflowScope, run: Run) -> None:
        state = run.steps.get(run.current) if run.current else None
        if state is None or state.job_id is None or state.expires_at is None:
            self._fail(run, "workflow_state_invalid")
            return
        job = self.queue.get(scope.tenant, state.job_id)
        if job is None:
            self._fail(run, "job_missing")
            return
        if job.status.terminal and job.updated_at.timestamp() < state.expires_at:
            if job.status is not JobStatus.SUCCEEDED:
                self._fail(run, "job_" + job.status.value)
                return
            try:
                state.result = JSON_OBJECT.validate_json(_bounded_json(job.result or {}))
            except ValueError:
                self._fail(run, "invalid_job_result")
                return
            state.status = StepStatus.SUCCEEDED
            self._event(run, "job_succeeded", run.current)
            run.current, run.status = None, RunStatus.RUNNING
        elif self.clock() >= state.expires_at:
            self._fail(run, "job_timeout")
