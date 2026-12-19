"""Point d'extension des quotas (implémentation réelle : lot V12).

Chaque route consommatrice entoure son travail de ``quotas.guard(...)``.
La réservation est prise avant le travail, confirmée (avec les tokens
réellement consommés) s'il réussit et remboursée s'il échoue : un appel en
erreur ne consomme jamais de quota.

Le backend par défaut ``Unlimited`` n'impose rien : c'est le comportement
antérieur à V12, conservé tant qu'aucun plan n'est configuré.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Protocol

from .contracts import Principal


class QuotaExceeded(Exception):
    def __init__(self, counter: str, retry_after: int) -> None:
        super().__init__(counter)
        self.counter = counter
        self.retry_after = retry_after


@dataclass
class Reservation:
    """Ce que la route renseigne avant de sortir du bloc ``guard``."""

    kind: str
    units: int = 1
    tokens: int = 0
    meta: dict[str, str] = field(default_factory=dict)
    charge_on_failure: bool = False  # Streamed partial content cannot be refunded.


class QuotaBackend(Protocol):
    def guard(self, principal: Principal, kind: str, units: int = 1,
              idempotency_key: str | None = None,
              estimate_tokens: int = 0): ...  # -> AsyncContextManager[Reservation]

    def priority_floor(self, principal: Principal) -> int: ...

    def max_document_bytes(self, principal: Principal) -> int | None: ...

    def usage(self, principal: Principal): ...


class Unlimited:
    """Aucun plan configuré : n'impose rien, ne compte rien."""

    name = "unlimited"

    @asynccontextmanager
    async def guard(self, principal: Principal, kind: str, units: int = 1,
                    idempotency_key: str | None = None,
                    estimate_tokens: int = 0) -> AsyncIterator[Reservation]:
        yield Reservation(kind=kind, units=units)

    def priority_floor(self, principal: Principal) -> int:
        return 0

    def max_document_bytes(self, principal: Principal) -> int | None:
        return None

    def usage(self, principal: Principal):
        return None
