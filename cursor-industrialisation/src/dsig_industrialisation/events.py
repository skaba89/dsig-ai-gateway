"""Contrats d'événements inter-SaaS (C15). Aucune intégration de production."""

from __future__ import annotations

import re
from typing import Any

EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_.]{2,80}$")
REQUIRED = (
    "event_id", "type", "version", "tenant_id", "producer", "idempotency_key", "occurred_at", "payload",
)


def validate_event(event: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for field in REQUIRED:
        if event.get(field) in (None, ""):
            findings.append({"code": "required", "message": f"Champ obligatoire manquant : {field}."})
    if event.get("type") and not EVENT_TYPE.fullmatch(str(event.get("type"))):
        findings.append({"code": "type", "message": "Type d'événement invalide."})
    if str(event.get("version", "")).count(".") != 2:
        findings.append({"code": "version", "message": "La version d'événement doit être semver (x.y.z)."})
    payload = event.get("payload")
    if not isinstance(payload, dict):
        findings.append({"code": "payload", "message": "La charge doit être un objet."})
        return findings
    payload_tenant = payload.get("tenant_id")
    if payload_tenant and payload_tenant != event.get("tenant_id"):
        findings.append({"code": "tenant_mismatch", "message": "La charge cite un autre tenant."})
    foreign = payload.get("foreign_tenant_ids") or []
    if foreign:
        findings.append({"code": "tenant_leak", "message": "La charge contient des tenants étrangers."})
    if event.get("producer") == event.get("tenant_id"):
        findings.append({
            "code": "producer",
            "message": "Le producteur doit être l'identifiant du service, pas le tenant.",
        })
    return findings
