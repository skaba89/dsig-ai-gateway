"""Contrats v1 partagés par les lots V11-V20 (routeur, quotas, cockpit).

Le cockpit (V14) et les SDK (V15) ne consomment que ces modèles : un lot qui
a besoin d'un champ supplémentaire l'ajoute ici, optionnel, dans une PR dédiée.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class EngineState(StrEnum):
    UP = "up"
    DOWN = "down"
    UNKNOWN = "unknown"


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class ModelInfo(BaseModel):
    """Un modèle déclaré au registre (V11)."""

    name: str
    engine: str
    tasks: list[str]
    licence: str
    memory_mib: int = Field(ge=0)
    enabled: bool
    installed: bool | None = None
    breaker: BreakerState = BreakerState.CLOSED
    fallback: str | None = None


class ModelList(BaseModel):
    engine_state: EngineState
    default_model: str
    models: list[ModelInfo]


class QuotaLimit(BaseModel):
    """Une limite d'un plan. ``limit`` absent = illimité pour ce compteur."""

    counter: str
    period: str
    limit: int | None = Field(default=None, ge=0)
    used: int = Field(ge=0)


class UsageView(BaseModel):
    """Consommation du tenant appelant (V12). Jamais celle d'un autre tenant."""

    tenant: str
    app: str
    plan: str
    limits: list[QuotaLimit]


# --- V21 : lecture d'administration, toujours limitée au tenant appelant ------

class CredentialInfo(BaseModel):
    """Une clé du tenant. Jamais l'empreinte ni la valeur de la clé."""

    id: str
    app: str
    scopes: list[str]
    expires_at: datetime | None = None
    status: str = Field(pattern=r"^(active|expiring|expired)$")


class OrganizationView(BaseModel):
    tenant: str
    applications: list[str]
    credentials: list[CredentialInfo]


class SecurityCheck(BaseModel):
    id: str
    ok: bool
    detail: str


class SecurityView(BaseModel):
    tenant: str
    checks: list[SecurityCheck]


class ConfigView(BaseModel):
    """Paramètres effectifs non secrets (liste blanche : aucune URL, aucun chemin)."""

    profile: str
    default_model: str
    allowed_models: list[str]
    num_ctx: int
    max_tokens_cap: int
    request_timeout_s: float
    min_interval_s: float
    max_waiters: int
    max_wait_s: float
    body_limit_bytes: int
    host_reserve_mib: int
    openapi_exposed: bool
    quotas_enabled: bool
    queue_enabled: bool
    database_enabled: bool
    rag_enabled: bool


class AdminJob(BaseModel):
    id: str
    type: str
    status: str
    priority: int
    attempts: int
    created_at: datetime
    updated_at: datetime


class AdminJobList(BaseModel):
    tenant: str
    scope: str = "active"
    jobs: list[AdminJob]


class AdminDocument(BaseModel):
    id: str
    collection: str
    filename: str
    mime_type: str
    size_bytes: int
    status: str
    created_at: datetime


class AdminDocumentList(BaseModel):
    tenant: str
    documents: list[AdminDocument]


class AuditEntry(BaseModel):
    """Métadonnées d'audit uniquement : le champ ``detail`` n'est jamais exposé."""

    id: int
    actor: str
    action: str
    target: str | None = None
    request_id: str | None = None
    occurred_at: datetime


class AuditList(BaseModel):
    tenant: str
    entries: list[AuditEntry]
