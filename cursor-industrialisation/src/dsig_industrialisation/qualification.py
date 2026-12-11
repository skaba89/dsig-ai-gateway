"""Standard de qualification des SaaS (C18). Aucun score sans preuve."""

from __future__ import annotations

from pathlib import Path

PRODUCTS = (
    ("dsig-crm-erp", "DSIG CRM & ERP"),
    ("kora-finance", "Kora Finance"),
    ("gestion-scolaire-pro", "Gestion Scolaire Pro"),
    ("minefleet-360", "MineFleet 360"),
    ("makitiplus", "MakitiPlus"),
    ("agri360-africa", "Agri360 Africa"),
    ("tender360-africa", "Tender360 Africa"),
    ("logistiq-360-africa", "LogistiQ 360 Africa"),
    ("habitalink-360", "HabitaLink 360"),
    ("guineecare-hospital-suite", "GuineeCare Hospital Suite"),
    ("rights360-africa", "Rights360 Africa"),
    ("coderoute-guinee", "CodeRoute Guinée"),
    ("adressage-villes-guinee", "Adressage des villes de Guinée"),
    ("prospection-dsig", "Solutions de prospection DSIG"),
)

CRITERIA = (
    "tests",
    "security",
    "backup",
    "restore",
    "capacity",
    "performance",
    "isolation",
    "secrets",
    "documentation",
    "rollback",
)


class QualificationError(ValueError):
    """Score ou dossier de qualification refusé."""


def dossier(product_id: str) -> dict:
    names = dict(PRODUCTS)
    if product_id not in names:
        raise QualificationError(f"Produit hors portefeuille DSIG : {product_id}.")
    return {
        "product_id": product_id,
        "name": names[product_id],
        "status": "not_audited",
        "score": None,
        "criteria": {item: "not_audited" for item in CRITERIA},
    }


def portfolio() -> list[dict]:
    return [dossier(product_id) for product_id, _name in PRODUCTS]


def record_evidence(product_id: str, evidence_file: Path) -> dict:
    """N'attribue pas de score. Enregistre seulement qu'une preuve existe."""
    current = dossier(product_id)
    if not evidence_file.is_file():
        raise QualificationError("Fichier de preuve introuvable.")
    text = evidence_file.read_text(encoding="utf-8")
    if "measured_result" not in text or "synthetic" in text.lower():
        raise QualificationError("La preuve doit être une mesure réelle, pas une fixture synthétique.")
    current["status"] = "evidence_recorded"
    current["score"] = None
    return current
