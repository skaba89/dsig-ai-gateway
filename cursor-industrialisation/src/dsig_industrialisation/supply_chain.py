"""Politique de construction d'images (C06). Aucune publication."""

from __future__ import annotations

from pathlib import Path


class SupplyChainError(RuntimeError):
    """Construction ou publication refusée."""


def plan_image_build(dockerfile: Path, *, publish: bool = False, allow_publish: bool = False) -> dict:
    if publish and not allow_publish:
        raise SupplyChainError("Publication GHCR refusée : DSIG_ALLOW_PUBLISH n'est pas accordé.")
    if publish:
        raise SupplyChainError("Cette campagne ne publie aucune image, même avec un drapeau local.")
    text = dockerfile.read_text(encoding="utf-8")
    problems = []
    if " AS " not in text and " as " not in text:
        problems.append("Build multi-stage absent.")
    if "\nUSER " not in f"\n{text}":
        problems.append("USER non déclaré.")
    if ":latest" in text:
        problems.append("Tag :latest interdit.")
    if "pip install" in text and "--prefix=/install" not in text and "requirements" not in text:
        problems.append("Installation de dépendances non bornée.")
    if problems:
        raise SupplyChainError(" ; ".join(problems))
    return {
        "dockerfile": dockerfile.name,
        "executed": False,
        "published": False,
        "tag_policy": "immutable-git-sha",
        "sbom": "syft",
        "scan": "trivy",
        "provenance": "github-attestation-template",
        "registry": "ghcr.io",
    }
