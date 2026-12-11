"""Notifications métier simulées (C12). Aucun fournisseur réel n'est contacté."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

CHANNELS = {"email", "sms", "whatsapp", "internal", "webhook"}


class TemporaryDeliveryError(RuntimeError):
    """Échec transitoire d'un transporteur simulé."""


class NotificationError(ValueError):
    """Message de notification refusé."""


class Notifier:
    def __init__(self, transport: Callable[[dict[str, Any]], str], *, attempts: int = 3) -> None:
        if attempts < 1:
            raise ValueError("Au moins une tentative est requise.")
        self.transport = transport
        self.attempts = attempts
        self._receipts: dict[str, dict[str, Any]] = {}

    def send(self, message: dict[str, Any]) -> dict[str, Any]:
        key = str(message.get("idempotency_key", ""))
        if not key:
            raise NotificationError("idempotency_key est obligatoire.")
        cached = self._receipts.get(key)
        if cached:
            return {**cached, "duplicate": True}
        if message.get("channel") not in CHANNELS:
            raise NotificationError("Canal de notification inconnu.")
        if not message.get("tenant_id") or not message.get("template_id"):
            raise NotificationError("tenant_id et template_id sont obligatoires.")
        locale = message.get("locale", "fr")
        if locale not in {"fr", "en", "es", "ar", "zh"}:
            raise NotificationError("Locale non prise en charge.")
        last_error: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                provider_id = self.transport(message)
            except TemporaryDeliveryError as exc:
                last_error = exc
                continue
            receipt = {
                "idempotency_key": key,
                "provider_id": provider_id,
                "attempts": attempt,
                "duplicate": False,
                "delivered": True,
            }
            self._receipts[key] = receipt
            return receipt
        raise NotificationError(f"Échec après {self.attempts} tentatives : {last_error}")


class ScriptedTransport:
    """Transporteur de test : aucun réseau."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.delivered: list[dict[str, Any]] = []

    def __call__(self, message: dict[str, Any]) -> str:
        if self.failures:
            self.failures -= 1
            raise TemporaryDeliveryError("fournisseur simulé indisponible")
        self.delivered.append(message)
        return f"sim-{len(self.delivered)}"
