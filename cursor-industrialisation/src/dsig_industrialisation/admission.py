"""Moteur d'admission des manifestes de déploiement (C04)."""

from __future__ import annotations

import re
from typing import Any

PRODUCT_ID = re.compile(r"^[a-z][a-z0-9-]{1,48}$")
SERVICE_NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,64}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
VOLUME_NAME = re.compile(r"^[a-z][a-z0-9-]{1,48}$")
DOMAIN = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")

CLASSIFICATIONS = {
    "public",
    "internal",
    "confidential",
    "personal",
    "personal_minors",
    "financial",
    "health",
}
STATUSES = {"admitted", "admitted_with_warnings", "refused"}


def _finding(code: str, message: str, severity: str = "error") -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message}


def validate_stack(manifests: list[dict[str, Any]], capacity: dict[str, Any] | None = None) -> dict[str, Any]:
    """Valide un lot de manifestes. N'invente aucune mesure de capacité."""
    findings: list[dict[str, str]] = []
    if not manifests:
        findings.append(_finding("empty_stack", "Aucun manifeste fourni."))
        return _report(findings, {"status": "unverified", "reason": "lot vide"})

    seen_products: set[str] = set()
    seen_ports: dict[int, str] = {}
    seen_volumes: dict[str, str] = {}
    services: dict[str, dict[str, Any]] = {}
    declared_memory = 0

    for manifest in manifests:
        product = str(manifest.get("product_id", ""))
        if not PRODUCT_ID.fullmatch(product):
            findings.append(_finding("product_id", f"Identifiant produit invalide : {product!r}."))
            continue
        if product in seen_products:
            findings.append(_finding("product_duplicate", f"Produit déclaré deux fois : {product}."))
        seen_products.add(product)
        findings.extend(_validate_manifest(manifest))
        for service in manifest.get("services") or []:
            if not isinstance(service, dict):
                findings.append(_finding("service_type", f"{product} : service mal formé."))
                continue
            name = str(service.get("name", ""))
            key = f"{product}/{name}"
            if key in services:
                findings.append(_finding("service_duplicate", f"Service en double : {key}."))
            services[key] = service
            resources = service.get("resources") or {}
            memory = resources.get("memory_mib")
            if isinstance(memory, int) and memory > 0:
                declared_memory += memory
            for binding in service.get("ports") or []:
                if not isinstance(binding, dict):
                    continue
                host = binding.get("host")
                if isinstance(host, int):
                    owner = seen_ports.get(host)
                    if owner:
                        findings.append(_finding(
                            "port_conflict", f"Port hôte {host} utilisé par {owner} et {key}.",
                        ))
                    else:
                        seen_ports[host] = key
                    if host < 1024 and name != "caddy":
                        findings.append(_finding(
                            "privileged_port", f"{key} publie le port privilégié {host}.",
                        ))
            for volume in service.get("volumes") or []:
                if not isinstance(volume, str):
                    continue
                owner = seen_volumes.get(volume)
                if owner and owner != key:
                    findings.append(_finding(
                        "volume_conflict", f"Volume {volume} partagé par {owner} et {key}.",
                    ))
                else:
                    seen_volumes[volume] = key

    for manifest in manifests:
        product = str(manifest.get("product_id", ""))
        for service in manifest.get("services") or []:
            if not isinstance(service, dict):
                continue
            for dependency in service.get("depends_on") or []:
                if not isinstance(dependency, str) or "/" not in dependency:
                    findings.append(_finding(
                        "dependency_format",
                        f"{product}/{service.get('name')} : dépendance {dependency!r} invalide.",
                    ))
                    continue
                if dependency not in services:
                    findings.append(_finding("dependency_missing", f"Dépendance absente : {dependency}."))

    capacity_report = _capacity(declared_memory, capacity, findings)
    return _report(findings, capacity_report, declared_memory)


def _validate_manifest(manifest: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    product = manifest.get("product_id", "")
    classification = manifest.get("data_classification")
    if classification not in CLASSIFICATIONS:
        findings.append(_finding(
            "classification", f"{product} : classification de données absente ou inconnue.",
        ))
    if not manifest.get("version"):
        findings.append(_finding("version", f"{product} : version absente."))
    domains = manifest.get("domains")
    if not isinstance(domains, list) or not domains:
        findings.append(_finding("domains", f"{product} : au moins un domaine est requis."))
    else:
        for domain in domains:
            if not isinstance(domain, str) or not DOMAIN.fullmatch(domain):
                findings.append(_finding("domain", f"{product} : domaine invalide {domain!r}."))
    for field in ("backup", "rollback", "migrations"):
        if not isinstance(manifest.get(field), dict):
            findings.append(_finding(field, f"{product} : bloc {field} absent."))
    backup = manifest.get("backup") if isinstance(manifest.get("backup"), dict) else {}
    if backup.get("required") is not True or not backup.get("method"):
        findings.append(_finding("backup_missing", f"{product} : sauvegarde obligatoire non décrite."))
    elif backup.get("restore_tested") is not True:
        findings.append(_finding(
            "restore_untested",
            f"{product} : la restauration n'est pas marquée comme testée.",
            "warning",
        ))
    rollback = manifest.get("rollback") if isinstance(manifest.get("rollback"), dict) else {}
    if rollback.get("strategy") not in {"previous_digest", "previous_release"}:
        findings.append(_finding("rollback_strategy", f"{product} : stratégie de rollback absente."))
    migrations = manifest.get("migrations") if isinstance(manifest.get("migrations"), dict) else {}
    if migrations.get("reversible") is False and rollback.get("database") != "restore_from_backup":
        findings.append(_finding(
            "irreversible_migration",
            f"{product} : migration irréversible sans restauration de sauvegarde.",
        ))
    if not isinstance(manifest.get("storage_budget_mib"), int) or manifest.get("storage_budget_mib", 0) <= 0:
        findings.append(_finding("storage_budget", f"{product} : budget stockage déclaré manquant."))
    services = manifest.get("services")
    if not isinstance(services, list) or not services:
        findings.append(_finding("services", f"{product} : aucun service."))
        return findings
    for service in services:
        if isinstance(service, dict):
            findings.extend(_validate_service(product, service))
    return findings


def _validate_service(product: str, service: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    name = str(service.get("name", ""))
    label = f"{product}/{name}"
    if not SERVICE_NAME.fullmatch(name):
        findings.append(_finding("service_name", f"Nom de service invalide : {name!r}."))
    image = str(service.get("image", ""))
    if not image or image.endswith(":latest") or ":latest@" in image:
        findings.append(_finding("image_tag", f"{label} : image immuable requise, :latest refusé."))
    if not DIGEST.fullmatch(str(service.get("digest", ""))):
        findings.append(_finding("digest", f"{label} : digest sha256 absent."))
    health = service.get("healthcheck")
    if not isinstance(health, dict) or not health.get("test") or not health.get("interval"):
        findings.append(_finding("healthcheck", f"{label} : healthcheck incomplet."))
    resources = service.get("resources")
    if not isinstance(resources, dict):
        findings.append(_finding("resources", f"{label} : budget CPU/RAM déclaré manquant."))
    else:
        cpus = resources.get("cpus")
        memory = resources.get("memory_mib")
        if not isinstance(cpus, (int, float)) or isinstance(cpus, bool) or cpus <= 0:
            findings.append(_finding("cpu_budget", f"{label} : budget CPU déclaré manquant."))
        if not isinstance(memory, int) or memory <= 0:
            findings.append(_finding("memory_budget", f"{label} : budget RAM déclaré manquant."))
    if not str(service.get("user", "")).strip():
        findings.append(_finding("user", f"{label} : utilisateur non-root non déclaré."))
    environment = service.get("environment", [])
    if not isinstance(environment, list):
        findings.append(_finding("environment", f"{label} : les variables doivent être une liste de noms."))
    else:
        for item in environment:
            if not isinstance(item, str) or not ENV_NAME.fullmatch(item) or "=" in item:
                findings.append(_finding("environment_value", f"{label} : variable interdite {item!r}."))
    for volume in service.get("volumes") or []:
        if not isinstance(volume, str) or not VOLUME_NAME.fullmatch(volume):
            findings.append(_finding("volume_name", f"{label} : volume invalide {volume!r}."))
    return findings


def _capacity(
    declared_memory: int, capacity: dict[str, Any] | None, findings: list[dict[str, str]],
) -> dict[str, Any]:
    if capacity is None:
        return {
            "status": "unverified",
            "declared_memory_mib": declared_memory,
            "reason": "Aucune mesure de capacité fournie par Codex.",
        }
    provenance = capacity.get("provenance")
    measured = capacity.get("mem_available_mib")
    measured_at = capacity.get("measured_at")
    provenance_ok = (
        provenance == "codex-measured" and isinstance(measured, int) and measured > 0 and measured_at
    )
    if not provenance_ok:
        findings.append(_finding(
            "capacity_provenance",
            "La capacité doit citer une mesure Codex (provenance, date, mémoire disponible).",
        ))
        return {"status": "rejected", "declared_memory_mib": declared_memory}
    fits = declared_memory <= measured
    if not fits:
        findings.append(_finding(
            "capacity_exceeded",
            f"Budget RAM déclaré {declared_memory} Mio supérieur à la mesure Codex {measured} Mio.",
        ))
    return {
        "status": "within_measured_budget" if fits else "exceeds_measured_budget",
        "declared_memory_mib": declared_memory,
        "measured_available_mib": measured,
        "measured_at": capacity.get("measured_at"),
    }


def _report(
    findings: list[dict[str, str]], capacity: dict[str, Any], declared_memory: int = 0,
) -> dict[str, Any]:
    errors = [item for item in findings if item["severity"] == "error"]
    warnings = [item for item in findings if item["severity"] == "warning"]
    if errors:
        status = "refused"
    elif warnings:
        status = "admitted_with_warnings"
    else:
        status = "admitted"
    if status not in STATUSES:
        status = "refused"
    return {
        "status": status,
        "declared_memory_mib": declared_memory,
        "capacity": capacity,
        "findings": findings,
        "error_count": len(errors),
        "warning_count": len(warnings),
    }
