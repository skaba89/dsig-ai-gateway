"""Grille de maturité Cursor, distincte du score opérationnel Codex."""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from .admission import validate_stack
from .release import ReleaseError, transition
from .scan import scan_tree
from .supply_chain import SupplyChainError, plan_image_build

Check = Callable[[], tuple[bool, str]]


def _sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 71 and value.startswith("sha256:")


def measured_image(base: Path) -> tuple[bool, str]:
    """Vrai si une construction locale a laissé un identifiant et n'a rien publié."""
    path = base / "evidence" / "image-build.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "preuve de build absente"
    size = data.get("size_bytes")
    ok = (
        data.get("engine") == "docker"
        and data.get("published") is False
        and data.get("pushed") is False
        and _sha256(data.get("image_id"))
        and _sha256(data.get("base_digest"))
        and isinstance(size, int)
        and size > 0
        and isinstance(data.get("built_at"), str)
    )
    detail = data.get("image_id") if ok else "preuve de build incomplète"
    return ok, str(detail)


def measured_trivy(base: Path) -> tuple[bool, str]:
    """Vrai si un rapport Trivy cite la même image et des comptes de sévérité."""
    path = base / "evidence" / "trivy-summary.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "rapport Trivy absent"
    counts = data.get("counts")
    required = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
    ok = (
        data.get("scanner") == "trivy"
        and isinstance(data.get("version"), str)
        and data.get("schema_version") == 2
        and data.get("artifact_type") == "container_image"
        and data.get("published") is False
        and _sha256(data.get("image_id"))
        and isinstance(counts, dict)
        and all(isinstance(counts.get(name), int) for name in required)
    )
    if not ok:
        return False, "rapport Trivy incomplet"
    high = counts["HIGH"]
    critical = counts["CRITICAL"]
    return True, f"HIGH={high} CRITICAL={critical}"


def _release() -> dict[str, Any]:
    return {
        "application": "example",
        "version": "0.1.0",
        "commit_sha": "a" * 40,
        "image_digest": "sha256:" + "b" * 64,
        "migrations": {"required": True, "reversible": True},
        "rollback_version": "0.0.1",
        "status": "qualified",
    }


def evaluate(root: Path, test_summary: dict[str, int | bool] | None = None) -> dict[str, Any]:
    base = root / "cursor-industrialisation"
    checks: list[tuple[str, str, int, bool, str]] = []

    def add(category: str, name: str, points: int, ok: bool, detail: str) -> None:
        checks.append((category, name, points if ok else 0, ok, detail))

    required = [
        "README.md", "AGENTS.md", "COORDINATION.md", "WORKSTREAMS.json",
        "ARCHITECTURE_REFERENCE.md", "DEPLOYMENT_CONTRACT.md", "PLATFORM_SERVICES.md",
        "DOCKER_STANDARDS.md", "CI_CD_STANDARDS.md", "RELEASE_MANAGEMENT.md",
        "ROLLBACK_STANDARD.md", "SECURITY_STANDARD.md", "AI_GATEWAY_INTEGRATION.md",
        "DESIGN_SYSTEM.md", "COCKPIT_DEVSECOPS.md", "SAAS_QUALIFICATION_STANDARD.md",
        "INTEGRATION_PLAN_CODEX.md", "PROJECT_STATUS.md", "QUALITY_EVIDENCE.md", "RISK_REGISTER.md",
    ]
    present = [name for name in required if (base / name).is_file()]
    add("documentation", "required_docs", 3, len(present) == len(required), f"{len(present)}/{len(required)}")
    coordination_path = base / "COORDINATION.md"
    coordination = coordination_path.read_text(encoding="utf-8") if coordination_path.is_file() else ""
    scopes_ok = "Périmètre Codex" in coordination and "Périmètre Cursor" in coordination
    add("documentation", "coordination_scopes", 1, scopes_ok, "périmètres")
    try:
        workstreams = json.loads((base / "WORKSTREAMS.json").read_text(encoding="utf-8"))
        owners = [item.get("owner") == "cursor" for item in workstreams]
        work_ok = isinstance(workstreams, list) and len(workstreams) >= 8 and all(owners)
    except (OSError, json.JSONDecodeError, AttributeError):
        work_ok = False
    add("documentation", "workstreams", 1, work_ok, "WORKSTREAMS.json")

    architecture_path = base / "ARCHITECTURE_REFERENCE.md"
    architecture = architecture_path.read_text(encoding="utf-8") if architecture_path.is_file() else ""
    expected = ("caddy", "postgresql", "postgis", "redis", "ollama")
    reference_ok = all(word in architecture.lower() for word in expected)
    add("architecture", "reference", 3, reference_ok, "composants")
    example = base / "contracts" / "examples" / "gestion-scolaire.manifest.json"
    conflict = base / "contracts" / "examples" / "port-conflict.manifest.json"
    try:
        admitted = validate_stack([json.loads(example.read_text(encoding="utf-8"))])
        refused = validate_stack(json.loads(conflict.read_text(encoding="utf-8")))
        architecture_ok = admitted["status"] == "admitted_with_warnings" and refused["status"] == "refused"
        capacity_ok = admitted["capacity"]["status"] == "unverified"
    except (OSError, json.JSONDecodeError):
        architecture_ok = False
        capacity_ok = False
    add("architecture", "schema_example", 7, architecture_ok, "admission exemple")
    add("architecture", "capacity_unverified", 5, capacity_ok, "pas de mesure fictive")

    compose_path = base / "templates" / "compose" / "saas-stack.compose.yaml"
    try:
        compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        api = compose["services"]["api"]
        compose_ok = all((
            api["healthcheck"]["test"], api["mem_limit"], api["cpus"], api["user"],
            compose["networks"]["private"]["internal"] is True,
            "api-data" in compose["volumes"],
            api["logging"]["options"]["max-size"],
        ))
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        compose_ok = False
    add("docker", "compose_policy", 5, compose_ok, "template compose")
    dockerfile = base / "templates" / "docker" / "Dockerfile.api"
    try:
        build_plan = plan_image_build(dockerfile)
        docker_policy = build_plan["executed"] is False and build_plan["published"] is False
    except (OSError, SupplyChainError):
        docker_policy = False
    add("docker", "dockerfile_policy", 4, docker_policy, "multi-stage non-root")
    try:
        plan_image_build(dockerfile, publish=True)
        publish_blocked = False
    except SupplyChainError:
        publish_blocked = True
    add("docker", "publish_blocked", 3, publish_blocked, "publication refusée")
    image_ok, image_detail = measured_image(base)
    add("docker", "image_built_and_scanned", 3, image_ok, image_detail)

    workflow = base / "ci-cd" / "reusable-python.yml"
    try:
        document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        permissions = document["permissions"]
        workflow_ok = permissions == {"contents": "read"} and "workflow_call" in document.get("on", {})
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        workflow_ok = False
    add("cicd", "reusable_workflow", 8, workflow_ok, "permissions minimales")
    try:
        transition(_release(), "deployed")
        release_blocked = False
    except ReleaseError:
        release_blocked = True
    add("cicd", "qualified_not_deployed", 6, release_blocked, "qualified n'autorise pas deployed")
    add(
        "cicd", "github_actions_executed", 6, False,
        "Workflows non exécutés sur GitHub pendant cette campagne",
    )

    findings = scan_tree(base)
    add("security", "secret_scan", 6, findings == [], f"{len(findings)} secret(s)")
    security_files = all((base / name).is_file() for name in (
        "templates/security/gitleaks.toml",
        "templates/security/workflow-permissions.yml",
        "SECURITY_STANDARD.md",
    ))
    add("security", "security_templates", 5, security_files, "templates")
    trivy_ok, trivy_detail = measured_trivy(base)
    build_id = ""
    image_path = base / "evidence" / "image-build.json"
    try:
        build_id = json.loads(image_path.read_text(encoding="utf-8")).get("image_id", "")
    except (OSError, json.JSONDecodeError):
        build_id = ""
    scan_path = base / "evidence" / "trivy-summary.json"
    try:
        scan_id = json.loads(scan_path.read_text(encoding="utf-8")).get("image_id", "")
    except (OSError, json.JSONDecodeError):
        scan_id = ""
    same_image = bool(build_id) and build_id == scan_id
    add("security", "trivy_executed", 4, trivy_ok and same_image, trivy_detail)

    services_ok = all((base / name).is_file() for name in (
        "contracts/openapi/identity.yaml",
        "contracts/openapi/notifications.yaml",
        "contracts/openapi/documents.yaml",
    ))
    add("services", "service_contracts", 10, services_ok, "contrats identité, notifications, documents")

    ai_path = base / "AI_GATEWAY_INTEGRATION.md"
    ai_doc = ai_path.read_text(encoding="utf-8") if ai_path.is_file() else ""
    openapi = base / "contracts" / "openapi" / "interconnection.yaml"
    try:
        spec = yaml.safe_load(openapi.read_text(encoding="utf-8"))
        paths = spec.get("paths", {})
        ai_ok = (
            "/v1/events" in paths
            and "dsig_gateway" in ai_doc
            and "api payante" in ai_doc.lower()
        )
    except (OSError, yaml.YAMLError):
        ai_ok = False
    add("interconnection", "gateway_and_events", 10, ai_ok, "SDK officiel cité, événements décrits")

    summary = test_summary or {}
    ran = int(summary.get("ran") or 0)
    failed = int(summary.get("failed") or 0)
    tests_ok = summary.get("passed") is True and failed == 0 and ran >= 20
    detail = f"ran={summary.get('ran', 0)} failed={summary.get('failed', 'non exécuté')}"
    add("tests", "unit_suite", 10, tests_ok, detail)

    by_category: dict[str, int] = {}
    maximum = {
        "architecture": 15, "docker": 15, "cicd": 20, "security": 15,
        "services": 10, "interconnection": 10, "tests": 10, "documentation": 5,
    }
    for category, _name, points, _ok, _detail in checks:
        by_category[category] = by_category.get(category, 0) + points
    return {
        "score": sum(by_category.values()),
        "maximum": 100,
        "categories": {
            key: {"score": by_category.get(key, 0), "maximum": value}
            for key, value in maximum.items()
        },
        "checks": [
            {"category": category, "name": name, "points": points, "passed": ok, "detail": detail}
            for category, name, points, ok, detail in checks
        ],
        "initial_score": 0,
    }


def assert_score_budget() -> None:
    """Garde-fou : la somme des points prévus reste 100."""
    source = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "add":
            points = node.args[2]
            if isinstance(points, ast.Constant) and isinstance(points.value, int):
                total += points.value
    if total != 100:
        raise RuntimeError(f"Budget de score incohérent : {total}")
