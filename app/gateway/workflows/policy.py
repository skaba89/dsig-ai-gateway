"""Approval policy: who may decide on an approval step (pure, no I/O).

The calling server authenticates the reviewer and supplies their tenant, roles and
any delegation it verified. This module only applies the rules of the versioned
definition; every refusal carries a stable code that is written to the audit log.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import ApprovalStep, Reviewer, WorkflowScope


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    code: str  # "authorized", "authorized_delegated" or the refusal reason
    on_behalf_of: str | None = None


def authorize(
    step: ApprovalStep, scope: WorkflowScope, workflow_id: str, requester: str,
    reviewer: Reviewer, now: float,
) -> Authorization:
    if reviewer.tenant != scope.tenant:
        return Authorization(False, "tenant_mismatch")
    if not step.allow_self_approval and reviewer.actor == requester:
        return Authorization(False, "self_approval")
    if step.required_role in reviewer.roles:
        return Authorization(True, "authorized")
    delegation = reviewer.delegation
    if delegation is None:
        return Authorization(False, "missing_role")
    if not step.allow_delegation:
        return Authorization(False, "delegation_not_allowed")
    if delegation.delegate != reviewer.actor:
        return Authorization(False, "delegation_not_for_reviewer")
    if delegation.workflow_id is not None and delegation.workflow_id != workflow_id:
        return Authorization(False, "delegation_out_of_scope")
    if not delegation.not_before <= now < delegation.not_after:
        return Authorization(False, "delegation_expired")
    if step.required_role not in delegation.roles or step.required_role not in reviewer.delegator_roles:
        return Authorization(False, "delegation_missing_role")
    if not step.allow_self_approval and delegation.delegator == requester:
        # The requester cannot approve through someone acting on their behalf.
        return Authorization(False, "self_approval")
    return Authorization(True, "authorized_delegated", delegation.delegator)
