"""Durable workflow audit trail in PostgreSQL ``audit_log`` (append-only, RLS).

Valkey keeps the *working* state of a run, with an expiry. Every governance fact
(start, decision, refused attempt, cancellation) is written here FIRST, in its own
transaction: if the write fails, the engine does not change the Valkey state and
the caller gets ``AuditUnavailable``. A decision that is not durably recorded is
therefore never reported as successful.

``workflow.started``, ``workflow.decision`` and ``workflow.cancelled`` are unique per
(tenant, run, step) thanks to the partial index of migration 0007: a retry is
idempotent and a second, different decision on the same step cannot be stored, even
if the Valkey state was lost in between. ``workflow.approval_denied`` is not unique:
every refused attempt is kept.

Only identifiers, codes and a redacted, bounded reason are stored. Run inputs are
never written (only their SHA-256).
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Protocol

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..db import tenant_tx as _tenant_tx


@contextmanager
def tenant_tx(engine: Engine, tenant_id: uuid.UUID):
    # Bounded well below the 30 s Valkey transition lease: a slow or locked database
    # fails the write (AuditUnavailable) instead of outliving the lease.
    with _tenant_tx(engine, tenant_id) as conn:
        conn.execute(text("SET LOCAL statement_timeout = '5s'"))
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        yield conn

UNIQUE_ACTIONS = frozenset({"workflow.started", "workflow.decision", "workflow.cancelled"})
MAX_REASON = 500
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# Credentials and long opaque tokens: masked even when typed in a human reason.
_SECRETISH = re.compile(
    r"(?i)\bbearer\s+\S+"
    r"|\b(?:api[_-]?key|token|secret|password|passwd|mot de passe|cle)\s*[:=]\s*\S+"
    r"|\b[A-Za-z0-9_\-+/]{32,}={0,2}"
)


class AuditUnavailable(Exception):
    """The durable audit trail could not be written or read; nothing was changed."""


def clean_reason(reason: str) -> str:
    text_ = _CONTROL.sub(" ", reason)
    text_ = _SECRETISH.sub("[masqué]", text_)
    return " ".join(text_.split())[:MAX_REASON]


@dataclass(frozen=True)
class AuditEntry:
    action: str
    actor: str
    workflow_id: str
    workflow_version: int
    run_id: str
    requester: str
    step_id: str = ""  # "" for run-level facts (start, cancellation)
    approver: str | None = None
    on_behalf_of: str | None = None
    decision: str | None = None  # approved | rejected | denied
    code: str | None = None  # policy outcome or refusal reason
    reason: str = ""
    transition: str = ""  # resulting run status or "unchanged"
    correlation_id: str | None = None
    extra: dict[str, str] = field(default_factory=dict)

    def detail(self) -> dict:
        data = asdict(self)
        for key in ("action", "actor", "correlation_id", "extra"):
            data.pop(key)
        data.update(self.extra)
        data["reason"] = clean_reason(self.reason)
        return data


class WorkflowAudit(Protocol):
    def record(self, tenant: str, entry: AuditEntry) -> dict:
        """Write ``entry``; for unique actions return the stored (first) row detail."""

    def find(self, tenant: str, action: str, run_id: str, step_id: str) -> dict | None: ...

    def history(self, tenant: str, run_id: str) -> list[dict]: ...


_INSERT = text(
    "INSERT INTO audit_log (tenant_id, actor, action, target, request_id, detail) "
    "VALUES (current_setting('app.tenant_id')::uuid, :actor, :action, :target, :rid, CAST(:detail AS jsonb)) "
    "ON CONFLICT (tenant_id, action, (detail->>'run_id'), (detail->>'step_id')) "
    "WHERE action IN ('workflow.started', 'workflow.decision', 'workflow.cancelled') DO NOTHING "
    "RETURNING id"
)
# Explicit tenant filter in addition to the forced RLS (defence in depth).
_FIND = text(
    "SELECT actor, request_id, detail, occurred_at FROM audit_log "
    "WHERE tenant_id = current_setting('app.tenant_id')::uuid AND action = :action "
    "AND detail->>'run_id' = :run AND detail->>'step_id' = :step ORDER BY id LIMIT 1"
)
_HISTORY = text(
    "SELECT action, actor, request_id, detail, occurred_at FROM audit_log "
    "WHERE tenant_id = current_setting('app.tenant_id')::uuid AND detail->>'run_id' = :run "
    "AND action LIKE 'workflow.%' ORDER BY id"
)


def _row(row) -> dict:
    return {**row.detail, "action": getattr(row, "action", None), "actor": row.actor,
            "correlation_id": row.request_id, "at": row.occurred_at.isoformat()}


class PostgresWorkflowAudit:
    """``WorkflowAudit`` over ``audit_log`` with the application role (RLS enforced)."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._tenants: dict[str, uuid.UUID] = {}

    def _tenant(self, slug: str) -> uuid.UUID:
        if slug not in self._tenants:
            try:
                with self.engine.begin() as conn:
                    tid = conn.execute(text("SELECT tenant_id_for_slug(:s)"), {"s": slug}).scalar()
            except SQLAlchemyError as exc:
                raise AuditUnavailable("audit database unavailable") from exc
            if tid is None:
                raise AuditUnavailable("unknown or inactive tenant")
            self._tenants[slug] = tid
        return self._tenants[slug]

    def record(self, tenant: str, entry: AuditEntry) -> dict:
        detail = json.dumps(entry.detail(), ensure_ascii=False, sort_keys=True)
        try:
            with tenant_tx(self.engine, self._tenant(tenant)) as conn:
                conn.execute(_INSERT, {"actor": entry.actor, "action": entry.action, "target": entry.run_id,
                                       "rid": entry.correlation_id, "detail": detail})
                if entry.action not in UNIQUE_ACTIONS:
                    return entry.detail()
                stored = conn.execute(_FIND, {"action": entry.action, "run": entry.run_id,
                                              "step": entry.step_id}).first()
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit write failed") from exc
        if stored is None:  # pragma: no cover - the row was inserted or already present
            raise AuditUnavailable("audit row not readable after write")
        return _row(stored)

    def find(self, tenant: str, action: str, run_id: str, step_id: str) -> dict | None:
        try:
            with tenant_tx(self.engine, self._tenant(tenant)) as conn:
                stored = conn.execute(_FIND, {"action": action, "run": run_id, "step": step_id}).first()
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit read failed") from exc
        return None if stored is None else _row(stored)

    def history(self, tenant: str, run_id: str) -> list[dict]:
        try:
            with tenant_tx(self.engine, self._tenant(tenant)) as conn:
                rows = conn.execute(_HISTORY, {"run": run_id}).all()
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit read failed") from exc
        return [_row(r) for r in rows]
