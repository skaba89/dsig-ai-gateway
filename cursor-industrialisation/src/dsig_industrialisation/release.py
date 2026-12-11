"""Cycle de vie des releases (C07). Une release qualifiée n'est pas déployable."""

from __future__ import annotations

import re
from typing import Any

STATES = ("development", "candidate", "qualified", "approved", "deployed", "retired")
SHA = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
NEXT = {
    "development": "candidate",
    "candidate": "qualified",
    "qualified": "approved",
    "approved": "deployed",
    "deployed": "retired",
}


class ReleaseError(ValueError):
    """Transition ou manifeste de release refusé."""


def validate_release(release: dict[str, Any]) -> None:
    if release.get("status") not in STATES:
        raise ReleaseError("Statut de release inconnu.")
    if not SHA.fullmatch(str(release.get("commit_sha", ""))):
        raise ReleaseError("commit_sha doit être un SHA Git de 40 caractères.")
    if not DIGEST.fullmatch(str(release.get("image_digest", ""))):
        raise ReleaseError("image_digest doit être un digest sha256.")
    if not release.get("application") or not release.get("version"):
        raise ReleaseError("application et version sont obligatoires.")
    if not release.get("rollback_version"):
        raise ReleaseError("rollback_version est obligatoire.")
    migrations = release.get("migrations")
    if not isinstance(migrations, dict) or "reversible" not in migrations:
        raise ReleaseError("Le caractère réversible des migrations doit être déclaré.")


def transition(
    release: dict[str, Any], target: str, evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Retourne une nouvelle release. Ne contacte aucun registre ni aucun hôte."""
    validate_release(release)
    evidence = evidence or {}
    current = release["status"]
    if NEXT.get(current) != target:
        raise ReleaseError(f"Transition {current} → {target} interdite.")
    if target == "qualified":
        tests = evidence.get("tests") or {}
        security = evidence.get("security") or {}
        if tests.get("unit") != "passed" or tests.get("integration") != "passed":
            raise ReleaseError("Qualification refusée : tests unitaires ou d'intégration non réussis.")
        if any(security.get(name) == "failed" for name in ("secrets", "dependencies", "image")):
            raise ReleaseError("Qualification refusée : contrôle de sécurité en échec.")
        if any(security.get(name) != "passed" for name in ("secrets", "dependencies", "image")):
            raise ReleaseError("Qualification refusée : contrôles de sécurité incomplets.")
    if target == "approved":
        approvals = evidence.get("approvals") or []
        if not approvals or any(not item.get("approver") or not item.get("at") for item in approvals):
            raise ReleaseError("Approbation humaine incomplète.")
    if target == "deployed":
        raise ReleaseError(
            "Le passage à déployé est hors campagne : intégration Codex et validation humaine requises.",
        )
    updated = dict(release)
    updated["status"] = target
    if target == "qualified":
        updated["qualified_at"] = evidence.get("qualified_at")
        updated["tests"] = evidence["tests"]
        updated["security"] = evidence["security"]
    if target == "approved":
        updated["approvals"] = evidence["approvals"]
    return updated
