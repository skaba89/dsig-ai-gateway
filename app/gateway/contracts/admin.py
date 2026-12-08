"""Contrats v1 partagés par les lots V11-V20 (routeur, quotas, cockpit).

Le cockpit (V14) et les SDK (V15) ne consomment que ces modèles : un lot qui
a besoin d'un champ supplémentaire l'ajoute ici, optionnel, dans une PR dédiée.
"""
from __future__ import annotations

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
