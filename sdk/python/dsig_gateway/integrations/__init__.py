"""Intégration des SaaS DSIG avec la passerelle (V16) — côté serveur uniquement.

Règle cardinale : **une application DSIG doit fonctionner sans la passerelle.**
`GatewayFeature.run()` ne lève jamais d'exception vers l'application : en cas
de drapeau désactivé, d'application suspendue, de passerelle indisponible, de
quota épuisé ou d'erreur, il renvoie un `Outcome` dégradé et l'application
poursuit son parcours normal (saisie manuelle, traitement différé...).

    feature = GatewayFeature("kora-finance", client_factory=GatewayClient.from_env)
    out = feature.run("résumé", lambda gw: gw.chat(prompt)["text"], fallback=None)
    if out.ok: ...            # résultat IA (aide, à valider par un humain)
    else: ...                 # parcours sans IA ; out.reason pour la supervision

Drapeau : variable d'environnement du catalogue (ex. DSIG_AI_KORA_FINANCE=1).
**Absente = désactivée.** Les applications `synthetic_only` exigent en plus
DSIG_AI_SYNTHETIC_DATA=1 (environnement de démonstration explicitement
déclaré) ; une application `suspended` ne peut jamais appeler la passerelle.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from typing import Any, Generic, TypeVar

import httpx

from .. import AuthenticationError, GatewayClient, GatewayError, PermissionDeniedError, QuotaExceededError

__all__ = ["CATALOG", "GatewayFeature", "Outcome", "app_status"]
T = TypeVar("T")
log = logging.getLogger("dsig_gateway.integrations")

CATALOG: dict[str, dict[str, Any]] = json.loads(
    resources.files(__package__).joinpath("catalog.json").read_text("utf-8"))["apps"]


@dataclass(frozen=True)
class Outcome(Generic[T]):  # noqa: UP046 - le SDK reste compatible Python 3.11
    ok: bool
    value: T | None
    # enabled | disabled | suspended | synthetic_required | circuit_open | quota_exceeded
    # | unavailable | misconfigured | error
    reason: str
    request_id: str | None = None


def app_status(app: str) -> str:
    """Statut effectif d'une application selon le catalogue et son drapeau."""
    entry = CATALOG.get(app)
    if entry is None:
        raise KeyError(f"application inconnue du catalogue : {app}")
    if entry["status"] == "suspended":
        return "suspended"
    if os.getenv(entry["flag"], "") != "1":
        return "disabled"
    if entry["status"] == "synthetic_only" and os.getenv("DSIG_AI_SYNTHETIC_DATA", "") != "1":
        return "synthetic_required"
    return "enabled"


class GatewayFeature:
    """Appel protégé : drapeau, coupe-circuit local, aucune exception vers l'appelant."""

    def __init__(self, app: str, client_factory: Callable[[], GatewayClient], *, failure_threshold: int = 3,
                 open_seconds: float = 60, clock: Callable[[], float] = time.monotonic) -> None:
        app_status(app)  # application inconnue : erreur de programmation, levée à l'initialisation
        self.app = app
        self._factory = client_factory
        self._client: GatewayClient | None = None
        self._threshold, self._open_s, self._clock = failure_threshold, open_seconds, clock
        self._failures, self._opened_at = 0, None
        self._lock = threading.Lock()

    def _get_client(self) -> GatewayClient:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def _circuit_open(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            if self._clock() - self._opened_at >= self._open_s:
                self._opened_at = None  # demi-ouverture : un essai est autorisé
                self._failures = self._threshold - 1
                return False
            return True

    def _record(self, success: bool) -> None:
        with self._lock:
            if success:
                self._failures, self._opened_at = 0, None
            else:
                self._failures += 1
                if self._failures >= self._threshold:
                    self._opened_at = self._clock()

    def run(self, use_case: str, call: Callable[[GatewayClient], T], fallback: T | None = None) -> Outcome[T]:
        status = app_status(self.app)
        if status != "enabled":
            return Outcome(False, fallback, status)
        if self._circuit_open():
            return Outcome(False, fallback, "circuit_open")
        try:
            value = call(self._get_client())
        except QuotaExceededError as e:
            # Quota épuisé : décision commerciale, pas une panne ; le circuit reste fermé.
            log.warning("ia %s/%s : quota épuisé (request_id=%s)", self.app, use_case, e.request_id)
            return Outcome(False, fallback, "quota_exceeded", e.request_id)
        except (AuthenticationError, PermissionDeniedError) as e:
            log.error("ia %s/%s : clé refusée (%s) — configuration à corriger", self.app, use_case, e.code)
            self._record(False)
            return Outcome(False, fallback, "misconfigured", e.request_id)
        except GatewayError as e:
            log.warning("ia %s/%s : %s %s (request_id=%s)", self.app, use_case, e.status, e.code,
                        e.request_id)
            self._record(False)
            return Outcome(False, fallback, "unavailable" if e.status >= 500 else "error", e.request_id)
        except (httpx.HTTPError, KeyError, ValueError) as e:
            # Passerelle injoignable, clé absente de l'environnement, réponse inattendue.
            log.warning("ia %s/%s : %s", self.app, use_case, type(e).__name__)
            self._record(False)
            return Outcome(False, fallback, "unavailable")
        self._record(True)
        return Outcome(True, value, "enabled")
