"""Contrat du cockpit DevSecOps (C17). Fixtures synthétiques uniquement."""

from __future__ import annotations

import html
from typing import Any

MODULES = (
    "portfolio",
    "repositories",
    "pull_requests",
    "pipelines",
    "versions",
    "releases",
    "artifacts",
    "vulnerabilities",
    "deployments",
    "approvals",
    "rollbacks",
    "history",
    "maturity",
    "risks",
    "documentation",
)


class CockpitError(ValueError):
    """Snapshot cockpit refusé."""


def load_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    if snapshot.get("fixture_kind") != "synthetic":
        raise CockpitError("Seules les fixtures synthétiques sont acceptées avant le contrat Codex.")
    if snapshot.get("source") in {"vps", "vps-live", "production", "codex-live"}:
        raise CockpitError("Un collecteur live n'est pas branché par cette campagne.")
    missing = [name for name in MODULES if name not in snapshot.get("modules", {})]
    if missing:
        raise CockpitError(f"Modules manquants : {', '.join(missing)}.")
    for name, rows in snapshot["modules"].items():
        if not isinstance(rows, list):
            raise CockpitError(f"Le module {name} doit être une liste.")
        for row in rows:
            blob = " ".join(str(value) for value in row.values())
            if "BEGIN " in blob and "PRIVATE KEY" in blob:
                raise CockpitError("Secret détecté dans une fixture cockpit.")
    return snapshot


def render_html(snapshot: dict[str, Any]) -> str:
    loaded = load_snapshot(snapshot)
    parts = [
        "<!DOCTYPE html>",
        "<html lang=\"fr\"><head><meta charset=\"utf-8\">"
        "<title>Cockpit DSIG — fixture synthétique</title></head>",
        "<body>",
        "<p>Fixture synthétique. Aucune donnée de production et aucun collecteur VPS.</p>",
    ]
    for name in MODULES:
        parts.append(f"<section><h2>{html.escape(name)}</h2><ul>")
        for row in loaded["modules"][name]:
            label = html.escape(str(row.get("label", row)))
            parts.append(f"<li>{label}</li>")
        parts.append("</ul></section>")
    parts.append("</body></html>")
    page = "\n".join(parts)
    if any(ord(char) > 0x2600 for char in page):
        raise CockpitError("Le rendu cockpit ne contient pas d'emoji.")
    return page
