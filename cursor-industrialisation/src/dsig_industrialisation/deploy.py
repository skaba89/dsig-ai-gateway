"""Préparation de déploiement (C08). Dry-run local uniquement."""

from __future__ import annotations

from typing import Any

from .admission import validate_stack

REFUSED_TARGETS = {"ovh", "vps", "production", "prod"}


class DeployRefused(RuntimeError):
    """Déploiement réel ou cible non locale refusé."""


def prepare(manifests: list[dict[str, Any]], *, mode: str = "dry-run", target: str = "local",
            capacity: dict[str, Any] | None = None) -> dict[str, Any]:
    if target.lower() in REFUSED_TARGETS or target.lower() != "local":
        raise DeployRefused(f"Cible {target!r} refusée. Cette campagne reste locale.")
    if mode != "dry-run":
        raise DeployRefused("Seul le mode dry-run est autorisé. Aucun conteneur n'est démarré.")
    admission = validate_stack(manifests, capacity)
    steps = [
        "valider les manifestes",
        "vérifier la cible locale",
        "constater l'intention de sauvegarde sans l'exécuter",
        "vérifier les digests déclarés",
        "ordonner les dépendances",
        "lister les healthchecks",
        "produire le rapport de qualification",
    ]
    return {
        "mode": "dry-run",
        "target": "local",
        "executed": False,
        "remote_contact": False,
        "steps": steps,
        "admission": admission,
        "promotable": (
            admission["status"] == "admitted"
            and admission["capacity"]["status"] == "within_measured_budget"
        ),
    }
