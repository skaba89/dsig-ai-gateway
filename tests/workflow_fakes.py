"""In-memory ``WorkflowAudit`` for tests without PostgreSQL (same uniqueness rules).

Production uses ``PostgresWorkflowAudit``; the real database behaviour (RLS,
append-only, unique index, transactions) is covered by
``tests/integration/test_v27_governance.py``."""
from __future__ import annotations

from gateway.workflows.audit import UNIQUE_ACTIONS, AuditEntry, AuditUnavailable


class MemoryAudit:
    def __init__(self) -> None:
        self.rows: list[tuple[str, dict]] = []
        self.fail = False

    def record(self, tenant: str, entry: AuditEntry) -> dict:
        if self.fail:
            raise AuditUnavailable("audit write failed")
        row = {**entry.detail(), "action": entry.action, "actor": entry.actor,
               "correlation_id": entry.correlation_id}
        if entry.action in UNIQUE_ACTIONS:
            stored = self.find(tenant, entry.action, entry.run_id, entry.step_id)
            if stored is not None:
                return stored
        self.rows.append((tenant, row))
        return row

    def find(self, tenant, action, run_id, step_id):
        if self.fail:
            raise AuditUnavailable("audit read failed")
        return next((r for t, r in self.rows if t == tenant and r["action"] == action
                     and r["run_id"] == run_id and r["step_id"] == step_id), None)

    def history(self, tenant, run_id):
        return [r for t, r in self.rows if t == tenant and r["run_id"] == run_id]
