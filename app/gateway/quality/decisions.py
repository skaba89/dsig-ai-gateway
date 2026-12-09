"""Validation humaine et historique durable des décisions de qualité (V31).

Règles, toutes vérifiées ici et non par l'appelant :

- un rapport ``blocked`` ne peut pas être approuvé (seul un rejet est possible) ;
- un rapport ``review`` ne s'approuve qu'en prenant explicitement en compte
  chaque code de relecture (``acknowledged``) ;
- celui qui a soumis le document ne valide pas sa propre soumission ;
- le validateur doit porter le rôle exigé ;
- une seule décision par rapport (``digest``) et par tenant : le rejeu identique
  est idempotent, une décision contraire est refusée ;
- la décision n'est réputée prise qu'une fois écrite dans ``audit_log``.

L'historique ne contient ni montant ni texte du document : le condensat du
rapport, les codes d'anomalie et la décision suffisent à la traçabilité.
"""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..workflows.audit import AuditUnavailable, clean_reason, tenant_tx
from .engine import QualityReport

APPROVER_ROLE = "quality-approver"
ACTION = "quality.decision"


class QualityRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class QualityConflict(Exception):
    """Une autre décision a déjà été enregistrée pour ce rapport."""


@dataclass(frozen=True)
class QualityDecision:
    digest: str
    policy_id: str
    report_decision: str
    decision: Literal["approved", "rejected"]
    submitted_by: str
    reviewer: str
    acknowledged: tuple[str, ...]
    issue_codes: tuple[str, ...]
    reason: str
    decided_at: str

    def detail(self) -> dict:
        d = asdict(self)
        d["acknowledged"] = list(self.acknowledged)
        d["issue_codes"] = list(self.issue_codes)
        return d

    def same_decision(self, other: dict) -> bool:
        return (other.get("decision"), other.get("reviewer")) == (self.decision, self.reviewer)


def decide(report: QualityReport, *, submitted_by: str, reviewer: str, reviewer_roles: frozenset[str],
           approve: bool, acknowledged: tuple[str, ...] = (), reason: str = "",
           now: datetime | None = None) -> QualityDecision:
    """Construit une décision valide ou lève ``QualityRefused`` (rien n'est écrit)."""
    submitted_by, reviewer = submitted_by.strip(), reviewer.strip()
    if not submitted_by or not reviewer:
        raise QualityRefused("missing_actor", "demandeur et validateur obligatoires")
    if submitted_by == reviewer:
        raise QualityRefused("self_validation", "le demandeur ne valide pas sa propre soumission")
    if APPROVER_ROLE not in reviewer_roles:
        raise QualityRefused("missing_role", f"rôle « {APPROVER_ROLE} » exigé")
    reason = clean_reason(reason)
    if approve:
        if report.decision == "blocked":
            raise QualityRefused("blocked", "rapport bloquant : corriger les valeurs avant toute approbation")
        missing = sorted({i.code for i in report.to_review} - set(acknowledged))
        if missing:
            raise QualityRefused("unacknowledged",
                                 "points de relecture non pris en compte : " + ", ".join(missing))
    elif not reason:
        raise QualityRefused("missing_reason", "un rejet doit être motivé")
    at = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
    return QualityDecision(report.digest, report.policy_id, report.decision,
                           "approved" if approve else "rejected", submitted_by, reviewer,
                           tuple(sorted(set(acknowledged))), tuple(sorted({i.code for i in report.issues})),
                           reason, at)


class QualityHistory(Protocol):
    def record(self, tenant: str, decision: QualityDecision, correlation_id: str | None = None) -> dict:
        """Écrit la décision ; rend la décision stockée (la première) ; lève QualityConflict."""

    def history(self, tenant: str, digest: str) -> list[dict]: ...


def _settle(decision: QualityDecision, stored: dict | None) -> dict:
    if stored is None:
        return decision.detail()
    if not decision.same_decision(stored):
        raise QualityConflict("une décision différente a déjà été enregistrée pour ce rapport")
    return stored


class MemoryQualityHistory:
    """Doublure en mémoire, mêmes règles (tests unitaires)."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, dict]] = []
        self.fail = False
        self._lock = threading.Lock()

    def record(self, tenant: str, decision: QualityDecision, correlation_id: str | None = None) -> dict:
        if self.fail:
            raise AuditUnavailable("audit write failed")
        with self._lock:
            stored = next((d for t, d in self.rows if t == tenant and d["digest"] == decision.digest), None)
            result = _settle(decision, stored)
            if stored is None:
                self.rows.append((tenant, decision.detail()))
            return result

    def history(self, tenant: str, digest: str) -> list[dict]:
        return [d for t, d in self.rows if t == tenant and d["digest"] == digest]


# Le verrou consultatif de transaction sérialise les décisions concurrentes sur un
# même rapport sans index dédié (pas de migration) ; RLS filtre par tenant.
_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(current_setting('app.tenant_id') || :d, 31))")
_FIND = text(
    "SELECT detail FROM audit_log WHERE tenant_id = current_setting('app.tenant_id')::uuid "
    "AND action = 'quality.decision' AND target = :d ORDER BY id LIMIT 1")
_INSERT = text(
    "INSERT INTO audit_log (tenant_id, actor, action, target, request_id, detail) "
    "VALUES (current_setting('app.tenant_id')::uuid, :actor, 'quality.decision', :d, :rid, "
    "CAST(:detail AS jsonb))")
_HISTORY = text(
    "SELECT detail FROM audit_log WHERE tenant_id = current_setting('app.tenant_id')::uuid "
    "AND action = 'quality.decision' AND target = :d ORDER BY id")


class PostgresQualityHistory:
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

    def record(self, tenant: str, decision: QualityDecision, correlation_id: str | None = None) -> dict:
        try:
            with tenant_tx(self.engine, self._tenant(tenant)) as conn:
                conn.execute(_LOCK, {"d": decision.digest})
                row = conn.execute(_FIND, {"d": decision.digest}).first()
                result = _settle(decision, None if row is None else dict(row[0]))
                if row is None:
                    conn.execute(_INSERT, {"actor": decision.reviewer, "d": decision.digest,
                                           "rid": correlation_id,
                                           "detail": json.dumps(decision.detail(), ensure_ascii=False,
                                                                sort_keys=True)})
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit write failed") from exc
        return result

    def history(self, tenant: str, digest: str) -> list[dict]:
        try:
            with tenant_tx(self.engine, self._tenant(tenant)) as conn:
                return [dict(r[0]) for r in conn.execute(_HISTORY, {"d": digest})]
        except SQLAlchemyError as exc:
            raise AuditUnavailable("audit read failed") from exc
