"""Application-bound, immutable quality snapshots in PostgreSQL."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import DecimalException
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .contracts.common import Principal
from .contracts.quality import (
    QualityAssessment,
    QualityDossier,
    QualityDossierCreate,
    QualityEvidenceRef,
    QualityIssueView,
)
from .quality import Candidate, Issue, QualityConflict, QualityReport, evaluate, get_policy
from .quality.decisions import PostgresQualityHistory, QualityDecision
from .quality.engine import policy_fingerprint
from .workflows.audit import AuditUnavailable, tenant_tx

_FIND_VERSION = text("""
    SELECT id, reference, version, policy_id, digest, input_digest, submitted_by, submitted_at, assessment
    FROM quality_dossiers
    WHERE tenant_id = :tenant AND app_slug = :app AND reference = :reference AND version = :version
""")
_FIND_ID = text("""
    SELECT d.id, d.reference, d.version, d.policy_id, d.digest, d.submitted_by, d.submitted_at, d.assessment,
           NOT EXISTS (
               SELECT 1 FROM quality_dossiers newer
               WHERE newer.tenant_id = d.tenant_id AND newer.app_slug = d.app_slug
                 AND newer.reference = d.reference AND newer.version > d.version
           ) AS is_current
    FROM quality_dossiers d WHERE d.tenant_id = :tenant AND d.app_slug = :app AND d.id = :id
""")
_LOCK_REFERENCE = text("""
    SELECT pg_advisory_xact_lock(
        hashtextextended(
            CAST(:tenant AS text) || ':' || CAST(:app AS text) || ':' || CAST(:reference AS text), 32
        )
    )
""")
_LATEST = text("""
    SELECT version, digest, assessment FROM quality_dossiers
    WHERE tenant_id = :tenant AND app_slug = :app AND reference = :reference
    ORDER BY version DESC LIMIT 1
""")
_SUBMIT = text("""
    INSERT INTO quality_dossiers (
        id, tenant_id, app_slug, reference, version, policy_id, digest, input_digest, submitted_by, assessment
    ) VALUES (:id, :tenant, :app, :reference, :version, :policy_id, :digest, :input_digest, :actor,
              CAST(:assessment AS jsonb))
    ON CONFLICT (tenant_id, app_slug, reference, version) DO NOTHING
    RETURNING id, reference, version, policy_id, digest, submitted_by, submitted_at, assessment
""")


class QualityScopeUnavailable(Exception):
    """The authenticated tenant/application is not provisioned in PostgreSQL."""


class QualityPolicyUnavailable(Exception):
    """The requested policy is unavailable in this application."""


class QualityCandidatesInvalid(Exception):
    """The candidate values are outside the evaluation domain."""


class QualityVersionSuperseded(QualityConflict):
    """Another version is current for the same document reference."""


def _fingerprint(value: dict) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _subject(app: str, dossier_id: UUID, version: int) -> str:
    return f"quality:{app}:{dossier_id}:{version}"


def _input_digest(body: QualityDossierCreate) -> str:
    data = body.model_dump(mode="json")
    # Preserve the input fingerprints of versions stored before the optional proof fields.
    for key in ("document_sha256", "previous_digest", "corrections"):
        if not data[key]:
            del data[key]
    for candidate in data["candidates"]:
        for key in ("method", "evidence_sha256"):
            if candidate[key] is None:
                del candidate[key]
    return _fingerprint(data)


def _lock_reference(conn: Connection, scope: dict) -> None:
    if conn.get_isolation_level() != "READ COMMITTED":
        raise AuditUnavailable("quality versioning requires READ COMMITTED")
    conn.execute(_LOCK_REFERENCE, scope)


def _assessment(report: QualityReport, fingerprint: str, body: QualityDossierCreate) -> QualityAssessment:
    # Keep decision inputs and field provenance. Document values and excerpts belong
    # in the authenticated producer's source system.
    return QualityAssessment(
        evaluated_on=report.evaluated_on,
        policy_fingerprint=fingerprint,
        decision=report.decision,
        validated_fields=sorted(report.values),
        corrected_fields=list(report.corrected_fields),
        checks_passed=list(report.checks_passed),
        checks_skipped=list(report.checks_skipped),
        document_sha256=body.document_sha256,
        previous_digest=body.previous_digest,
        issues=[
            QualityIssueView(
                id=issue.id, code=issue.code, severity=issue.severity, field=issue.field,
                sources=[QualityEvidenceRef(origin=s.origin, page=s.page, confidence=s.confidence,
                                            method=s.method, evidence_sha256=s.evidence_sha256)
                         for s in issue.sources],
            )
            for issue in report.issues
        ],
    )


def decision_report(dossier: QualityDossier, app: str) -> QualityReport:
    """Reconstruct exactly the input used by the V31 decision gate from durable state."""
    snapshot = dossier.assessment
    return QualityReport(
        subject=_subject(app, dossier.id, dossier.version), policy_id=dossier.policy_id, app=app,
        decision=snapshot.decision, values={},
        issues=tuple(Issue(id=i.id, code=i.code, severity=i.severity, field=i.field, message="")
                     for i in snapshot.issues),
        checks_passed=tuple(snapshot.checks_passed), checks_skipped=tuple(snapshot.checks_skipped),
        ignored_fields=(), corrected_fields=tuple(snapshot.corrected_fields),
        evaluated_on=snapshot.evaluated_on, digest=dossier.digest,
    )


class QualityDossiers:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @contextmanager
    def _scoped(self, principal: Principal) -> Iterator[tuple[Connection, dict]]:
        with self.engine.begin() as conn:
            tenant = conn.execute(
                text("SELECT tenant_id_for_slug(:slug)"), {"slug": principal.tenant},
            ).scalar()
        if tenant is None:
            raise QualityScopeUnavailable
        params = {"tenant": tenant, "app": principal.app}
        with tenant_tx(self.engine, tenant) as conn:
            app_id = conn.execute(text(
                "SELECT id FROM applications WHERE tenant_id = :tenant AND slug = :app"
            ), params).scalar()
            if app_id is None:
                raise QualityScopeUnavailable
            conn.execute(text("SELECT set_config('app.quality_app', :app, true)"), params)
            yield conn, params

    def get(self, principal: Principal, dossier_id: UUID) -> QualityDossier | None:
        with self._scoped(principal) as (conn, scope):
            stored = conn.execute(_FIND_ID, {**scope, "id": dossier_id}).mappings().one_or_none()
        return QualityDossier.model_validate(stored) if stored is not None else None

    def submit(
        self, principal: Principal, actor: str, body: QualityDossierCreate,
    ) -> tuple[QualityDossier, bool]:
        input_digest = _input_digest(body)
        with self._scoped(principal) as (conn, scope):
            params = {**scope, "reference": body.reference, "version": body.version}
            _lock_reference(conn, params)
            latest = conn.execute(_LATEST, params).mappings().one_or_none()
            existing = conn.execute(_FIND_VERSION, params).mappings().one_or_none()
            if existing is None:
                if latest is not None and latest["version"] >= body.version:
                    raise QualityVersionSuperseded
                if body.previous_digest is not None and (
                        latest is None or latest["digest"] != body.previous_digest):
                    raise QualityVersionSuperseded
                if body.corrections and (
                        body.previous_digest is None or body.document_sha256 is None or latest is None
                        or latest["assessment"].get("document_sha256") != body.document_sha256):
                    raise QualityCandidatesInvalid
                dossier_id = uuid4()
                try:
                    policy = get_policy(body.policy_id)
                except KeyError:
                    raise QualityPolicyUnavailable from None
                policy_app = {"guinea-tender-ia": "guinea-tender"}.get(principal.app, principal.app)
                if policy.app != policy_app:
                    raise QualityPolicyUnavailable
                try:
                    fields = {rule.name for rule in policy.fields}
                    corrected = {entry.field for entry in body.corrections}
                    if len(corrected) != len(body.corrections) or not corrected <= fields:
                        raise QualityCandidatesInvalid
                    candidates = [Candidate(**candidate.model_dump()) for candidate in body.candidates]
                    candidates.extend(
                        Candidate(entry.field, entry.raw, 100, "human", entry.page,
                                  evidence_sha256=entry.evidence_sha256)
                        for entry in body.corrections
                    )
                    report = evaluate(
                        policy, candidates,
                        subject=_subject(principal.app, dossier_id, body.version),
                        today=datetime.now(UTC).date(), upstream_reasons=body.upstream_flags,
                    )
                except (DecimalException, ValueError):
                    raise QualityCandidatesInvalid from None
                snapshot = _assessment(report, policy_fingerprint(policy), body)
                snapshot_json = snapshot.model_dump(mode="json")
                digest = _fingerprint({
                    "tenant": str(scope["tenant"]), "app": principal.app, "subject": report.subject,
                    "policy_id": policy.id, "input_digest": input_digest, "actor": actor,
                    "assessment": snapshot_json,
                })
                created = conn.execute(_SUBMIT, {
                    **params, "id": dossier_id, "policy_id": policy.id, "digest": digest,
                    "input_digest": input_digest, "actor": actor, "assessment": snapshot.model_dump_json(),
                }).mappings().one_or_none()
                if created is not None:
                    return QualityDossier.model_validate(created), True
                existing = conn.execute(_FIND_VERSION, params).mappings().one()
            if existing["input_digest"] != input_digest or existing["submitted_by"] != actor:
                raise QualityConflict("dossier version already exists")
            return QualityDossier.model_validate({
                **existing, "is_current": latest is not None and latest["version"] == body.version,
            }), False

    def record_decision(self, principal: Principal, dossier: QualityDossier,
                        decision: QualityDecision, correlation_id: str | None) -> dict:
        try:
            with self._scoped(principal) as (conn, scope):
                params = {**scope, "reference": dossier.reference}
                _lock_reference(conn, params)
                latest = conn.execute(_LATEST, params).mappings().one_or_none()
                if latest is None or (
                        latest["version"], latest["digest"]) != (dossier.version, dossier.digest):
                    raise QualityVersionSuperseded
                return PostgresQualityHistory.record_scoped(conn, decision, correlation_id)
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit write failed") from exc
