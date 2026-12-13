"""Plan de rollback (C09). Aucune migration de base n'est exécutée automatiquement."""

from __future__ import annotations

from typing import Any

from .release import validate_release


def plan(current: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    validate_release(current)
    validate_release(previous)
    if current["application"] != previous["application"]:
        raise ValueError("Le rollback compare deux releases de la même application.")
    reversible = current.get("migrations", {}).get("reversible") is True
    database = {
        "layer": "database",
        "automatic": False,
        "action": "review_down_revision" if reversible else "restore_from_verified_backup",
        "data_loss_possible": not reversible,
        "reason": (
            "Même une migration réversible n'est pas rejouée automatiquement."
            if reversible else
            "Migration irréversible : restauration d'une sauvegarde vérifiée, après validation humaine."
        ),
    }
    return {
        "application": current["application"],
        "from_version": current["version"],
        "to_version": previous["version"],
        "executed": False,
        "actions": [
            {
                "layer": "frontend",
                "automatic": True,
                "action": "select_previous_static_digest",
                "digest": previous["image_digest"],
            },
            {
                "layer": "backend",
                "automatic": True,
                "action": "select_previous_image",
                "digest": previous["image_digest"],
            },
            {
                "layer": "image",
                "automatic": True,
                "action": "pin_previous_digest",
                "digest": previous["image_digest"],
            },
            {
                "layer": "configuration",
                "automatic": False,
                "action": "review_previous_config_commit",
                "commit_sha": previous["commit_sha"],
            },
            database,
        ],
    }
