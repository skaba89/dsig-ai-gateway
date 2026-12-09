"""V21 : API d'administration en lecture seule (cockpit V14).

Chaque route ne renvoie que le tenant de la clé appelante (scope ``admin:read``) :
aucun paramètre ne permet d'en désigner un autre. Base et file sont en plus
filtrées par la RLS PostgreSQL et par le contrôle de tenant de la file.
Jamais d'empreinte de clé, d'URL de service, de chemin, ni de contenu de document.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .. import rag
from ..contracts import Principal
from ..contracts.admin import (
    AdminDocument,
    AdminDocumentList,
    AdminJob,
    AdminJobList,
    AuditEntry,
    AuditList,
    ConfigView,
    CredentialInfo,
    OrganizationView,
    SecurityCheck,
    SecurityView,
)
from ..db import tenant_tx
from ..deps import require_scope
from ..quota import Unlimited

router = APIRouter(prefix="/v1/admin", tags=["admin"])
ADMIN = require_scope("admin:read")
# Une clé qui expire dans moins de 7 jours est signalée (rotation à prévoir).
EXPIRING_S = 7 * 86_400


def _credentials(request: Request, tenant: str) -> list[CredentialInfo]:
    now = time.time()
    out = []
    for p, exp in request.app.state.keys.credentials(tenant):
        status = "active" if exp is None or exp - now > EXPIRING_S else (
            "expiring" if exp > now else "expired")
        out.append(CredentialInfo(
            id=p.credential_id, app=p.app, scopes=sorted(p.scopes), status=status,
            expires_at=datetime.fromtimestamp(exp, UTC) if exp is not None else None))
    return sorted(out, key=lambda c: (c.app, c.id))


@router.get("/organization", response_model=OrganizationView)
async def organization(request: Request, principal: Principal = Depends(ADMIN)) -> OrganizationView:
    creds = _credentials(request, principal.tenant)
    return OrganizationView(tenant=principal.tenant, applications=sorted({c.app for c in creds}),
                            credentials=creds)


@router.get("/security", response_model=SecurityView)
async def security(request: Request, principal: Principal = Depends(ADMIN)) -> SecurityView:
    s = request.app.state.settings
    creds = _credentials(request, principal.tenant)
    wildcard = [c.id for c in creds if "*" in c.scopes]
    no_expiry = [c.id for c in creds if c.expires_at is None]
    expiring = [c.id for c in creds if c.status != "active"]
    checks = [
        SecurityCheck(id="openapi_hidden", ok=not s.expose_openapi,
                      detail="schéma OpenAPI non publié" if not s.expose_openapi else "EXPOSE_OPENAPI actif"),
        SecurityCheck(id="quotas_enforced", ok=not isinstance(request.app.state.quotas, Unlimited),
                      detail="quotas stricts actifs" if s.quotas_enabled
                      else "aucun plan de quotas appliqué"),
        SecurityCheck(id="no_wildcard_keys", ok=not wildcard,
                      detail=f"{len(wildcard)} clé(s) au scope * : {', '.join(wildcard)}" if wildcard
                      else "aucune clé au scope *"),
        SecurityCheck(id="rotation_pending", ok=not expiring,
                      detail=f"{len(expiring)} clé(s) expirée(s) ou à moins de 7 jours" if expiring
                      else "aucune clé en fin de période de grâce"),
        SecurityCheck(id="body_limit", ok=s.body_limit_bytes <= 65_536,
                      detail=f"corps JSON limité à {s.body_limit_bytes} octets"),
    ]
    # Information, pas un échec : les clés V13 n'expirent qu'après une rotation.
    checks.append(SecurityCheck(
        id="keys_without_expiry", ok=True,
        detail=f"{len(no_expiry)} clé(s) sans expiration (rotation par scripts/keys.py)"))
    return SecurityView(tenant=principal.tenant, checks=checks)


@router.get("/config", response_model=ConfigView)
async def config(request: Request, principal: Principal = Depends(ADMIN)) -> ConfigView:
    s = request.app.state.settings
    st = request.app.state
    enterprise = st.db is not None
    return ConfigView(
        profile="enterprise" if enterprise else "ultra-lite", default_model=s.model,
        allowed_models=list(s.allowed_models), num_ctx=s.num_ctx, max_tokens_cap=s.max_tokens_cap,
        request_timeout_s=s.request_timeout_s, min_interval_s=s.min_interval_s,
        max_waiters=s.max_waiters, max_wait_s=s.max_wait_s, body_limit_bytes=s.body_limit_bytes,
        host_reserve_mib=s.host_reserve_mib, openapi_exposed=s.expose_openapi,
        quotas_enabled=s.quotas_enabled, queue_enabled=st.queue is not None,
        database_enabled=enterprise, rag_enabled=enterprise and st.embedder is not None)


@router.get("/jobs", response_model=AdminJobList)
async def jobs(request: Request, principal: Principal = Depends(ADMIN)) -> AdminJobList:
    q = request.app.state.queue
    if q is None:
        raise HTTPException(503, "queue_unavailable")
    try:
        views = await run_in_threadpool(q.active_jobs, principal.tenant)
    except RedisError:
        raise HTTPException(503, "queue_unavailable") from None
    return AdminJobList(tenant=principal.tenant, jobs=[
        AdminJob(id=v.id, type=v.type.value, status=v.status.value, priority=v.priority,
                 attempts=v.attempts, created_at=v.created_at, updated_at=v.updated_at) for v in views])


def _tenant_db(request: Request, principal: Principal):
    engine = request.app.state.db
    if engine is None:
        raise HTTPException(503, "database_unavailable")
    tid = rag.tenant_uuid(engine, principal.tenant)
    if tid is None:
        raise HTTPException(403, "tenant_not_provisioned")
    return engine, tid


def _rows(request: Request, principal: Principal, sql: str, limit: int) -> list:
    engine, tid = _tenant_db(request, principal)
    # Filtre explicite + RLS (SET LOCAL app.tenant_id) : deux barrières.
    with tenant_tx(engine, tid) as conn:
        return list(conn.execute(text(sql), {"t": tid, "n": limit}))


@router.get("/documents", response_model=AdminDocumentList)
async def documents(request: Request, limit: int = Query(50, ge=1, le=200),
                    principal: Principal = Depends(ADMIN)) -> AdminDocumentList:
    try:
        rows = await run_in_threadpool(
            _rows, request, principal,
            "SELECT id, collection, filename, mime_type, size_bytes, status, created_at FROM documents "
            "WHERE tenant_id = :t ORDER BY created_at DESC LIMIT :n", limit)
    except SQLAlchemyError:
        raise HTTPException(503, "database_unavailable") from None
    return AdminDocumentList(tenant=principal.tenant, documents=[
        AdminDocument(id=str(r.id), collection=r.collection, filename=r.filename, mime_type=r.mime_type,
                      size_bytes=r.size_bytes, status=r.status, created_at=r.created_at) for r in rows])


@router.get("/audit", response_model=AuditList)
async def audit(request: Request, limit: int = Query(100, ge=1, le=500),
                principal: Principal = Depends(ADMIN)) -> AuditList:
    try:
        rows = await run_in_threadpool(
            _rows, request, principal,
            "SELECT id, actor, action, target, request_id, occurred_at FROM audit_log "
            "WHERE tenant_id = :t ORDER BY occurred_at DESC, id DESC LIMIT :n", limit)
    except SQLAlchemyError:
        raise HTTPException(503, "database_unavailable") from None
    return AuditList(tenant=principal.tenant, entries=[
        AuditEntry(id=r.id, actor=r.actor, action=r.action, target=r.target, request_id=r.request_id,
                   occurred_at=r.occurred_at) for r in rows])
