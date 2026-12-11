"""Opt-in HTTP boundary for quality submission, human review and history."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from ..contracts.common import Principal
from ..contracts.quality import (
    QualityDecisionCreate,
    QualityDecisionView,
    QualityDossier,
    QualityDossierCreate,
    QualityDossierHistory,
)
from ..deps import require_scope
from ..quality import APPROVER_ROLE, PostgresQualityHistory, QualityConflict, QualityRefused, decide
from ..quality_dossiers import (
    QualityCandidatesInvalid,
    QualityDossiers,
    QualityPolicyUnavailable,
    QualityScopeUnavailable,
    QualityVersionSuperseded,
    decision_report,
)
from ..quality_http_access import QualityAccess, QualityActor
from ..workflows.audit import AuditUnavailable

router = APIRouter(prefix="/v1/quality/dossiers", tags=["quality"])


def _authorize(scope: str, *, approver: bool = False):
    def authorize(
        request: Request, principal: Principal = Depends(require_scope(scope)),
    ) -> tuple[Principal, QualityActor]:
        settings = request.app.state.settings
        if not settings.quality_api_enabled:
            raise HTTPException(503, "quality_disabled")
        if scope not in principal.scopes:
            raise HTTPException(403, "quality_scope_required")
        if settings.quality_access_file is None:
            raise HTTPException(503, "quality_access_unavailable")
        try:
            actor = QualityAccess(settings.quality_access_file).actor_for(principal)
        except (OSError, ValueError):
            raise HTTPException(503, "quality_access_unavailable") from None
        if actor is None or (approver and not actor.approver):
            raise HTTPException(403, "quality_access_denied")
        return principal, actor

    return authorize


SubmitAccess = Annotated[tuple[Principal, QualityActor], Depends(_authorize("quality:submit"))]
ReadAccess = Annotated[tuple[Principal, QualityActor], Depends(_authorize("quality:read"))]
DecideAccess = Annotated[tuple[Principal, QualityActor], Depends(_authorize("quality:decide", approver=True))]


def _dossiers(request: Request) -> QualityDossiers:
    engine = request.app.state.db
    if engine is None:
        raise HTTPException(503, "quality_database_unavailable")
    return QualityDossiers(engine)


def _get(request: Request, principal: Principal, dossier_id: UUID) -> QualityDossier:
    try:
        dossier = _dossiers(request).get(principal, dossier_id)
    except QualityScopeUnavailable:
        raise HTTPException(403, "quality_scope_unprovisioned") from None
    except SQLAlchemyError:
        raise HTTPException(503, "quality_database_unavailable") from None
    if dossier is None:
        raise HTTPException(404, "quality_dossier_not_found")
    return dossier


def _decision_view(dossier_id: UUID, stored: dict) -> QualityDecisionView:
    return QualityDecisionView(dossier_id=dossier_id, reason_code=stored["reason"], **stored)


@router.post("", status_code=201, responses={200: {"model": QualityDossier}})
def submit_quality_dossier(
    body: QualityDossierCreate, request: Request, response: Response, access: SubmitAccess,
) -> QualityDossier:
    """Evaluate the producer's candidates and submit an immutable version for review."""
    principal, actor = access
    try:
        dossier, created = _dossiers(request).submit(principal, actor.actor, body)
    except QualityScopeUnavailable:
        raise HTTPException(403, "quality_scope_unprovisioned") from None
    except QualityPolicyUnavailable:
        raise HTTPException(422, "quality_policy_unavailable") from None
    except QualityCandidatesInvalid:
        raise HTTPException(422, "quality_candidates_invalid") from None
    except QualityVersionSuperseded:
        raise HTTPException(409, "quality_version_superseded") from None
    except QualityConflict:
        raise HTTPException(409, "quality_version_conflict") from None
    except AuditUnavailable:
        raise HTTPException(503, "quality_audit_unavailable") from None
    except SQLAlchemyError:
        raise HTTPException(503, "quality_database_unavailable") from None
    if not created:
        response.status_code = 200
    return dossier


@router.get("/{dossier_id}")
def get_quality_dossier(dossier_id: UUID, request: Request, access: ReadAccess) -> QualityDossier:
    return _get(request, access[0], dossier_id)


@router.post("/{dossier_id}/decision")
def decide_quality_dossier(
    dossier_id: UUID, body: QualityDecisionCreate, request: Request, access: DecideAccess,
) -> QualityDecisionView:
    principal, actor = access
    dossier = _get(request, principal, dossier_id)
    if body.digest != dossier.digest:
        raise HTTPException(409, "quality_digest_mismatch")
    if not dossier.is_current:
        raise HTTPException(409, "quality_version_superseded")
    # The audit owner may purge decisions after 365 days. End the review window
    # before such a purge could allow a second decision on an old dossier.
    if datetime.now(UTC) >= dossier.submitted_at + timedelta(days=365):
        raise HTTPException(410, "quality_review_expired")
    try:
        decision = decide(
            decision_report(dossier, principal.app), submitted_by=dossier.submitted_by, reviewer=actor.actor,
            reviewer_roles=frozenset({APPROVER_ROLE}), approve=body.approve,
            acknowledged=tuple(body.acknowledged), reason=body.reason_code or "",
        )
        stored = _dossiers(request).record_decision(
            principal, dossier, decision, correlation_id=request.state.request_id,
        )
    except QualityRefused as exc:
        raise HTTPException(403 if exc.code == "self_validation" else 422, f"quality_{exc.code}") from None
    except QualityVersionSuperseded:
        raise HTTPException(409, "quality_version_superseded") from None
    except QualityScopeUnavailable:
        raise HTTPException(403, "quality_scope_unprovisioned") from None
    except QualityConflict:
        raise HTTPException(409, "quality_decision_conflict") from None
    except AuditUnavailable:
        raise HTTPException(503, "quality_audit_unavailable") from None
    return _decision_view(dossier_id, stored)


@router.get("/{dossier_id}/history")
def quality_dossier_history(dossier_id: UUID, request: Request, access: ReadAccess) -> QualityDossierHistory:
    principal, _ = access
    dossier = _get(request, principal, dossier_id)
    subject = decision_report(dossier, principal.app).subject
    try:
        decisions = PostgresQualityHistory(request.app.state.db).history(principal.tenant, subject)
    except AuditUnavailable:
        raise HTTPException(503, "quality_audit_unavailable") from None
    return QualityDossierHistory(
        dossier=dossier, decisions=[_decision_view(dossier_id, decision) for decision in decisions],
    )
