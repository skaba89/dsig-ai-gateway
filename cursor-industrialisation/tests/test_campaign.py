"""Contrôles locaux de la campagne Cursor C01–C20."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml
from dsig_industrialisation.admission import validate_stack
from dsig_industrialisation.cockpit import MODULES, CockpitError, load_snapshot, render_html
from dsig_industrialisation.deploy import DeployRefused, prepare
from dsig_industrialisation.design import validate_tokens
from dsig_industrialisation.documents import DocumentError, MemoryDocumentStore
from dsig_industrialisation.events import validate_event
from dsig_industrialisation.gateway import GatewayAdapter, GatewayAdapterError
from dsig_industrialisation.notifications import (
    NotificationError,
    Notifier,
    ScriptedTransport,
)
from dsig_industrialisation.qualification import QualificationError, portfolio, record_evidence
from dsig_industrialisation.release import ReleaseError, transition
from dsig_industrialisation.rollback import plan
from dsig_industrialisation.scan import scan_tree
from dsig_industrialisation.score import assert_score_budget, evaluate, measured_image, measured_trivy
from dsig_industrialisation.supply_chain import SupplyChainError, plan_image_build

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DIGEST = "sha256:" + ("ab" * 32)


def _service(name: str = "api", host: int = 18080, memory: int = 128) -> dict:
    return {
        "name": name,
        "image": f"example.invalid/dsig/{name}:1",
        "digest": DIGEST,
        "ports": [{"container": 8000, "host": host, "protocol": "tcp"}],
        "depends_on": [],
        "environment": [],
        "volumes": [f"{name}-data"],
        "healthcheck": {"test": ["CMD", "true"], "interval": "10s"},
        "resources": {"cpus": 0.2, "memory_mib": memory},
        "user": "10001:10001",
    }


def _manifest(product: str = "alpha", **service_changes: object) -> dict:
    service = _service()
    service.update(service_changes)
    return {
        "product_id": product,
        "version": "0.1.0",
        "data_classification": "internal",
        "domains": [f"{product}.dsig.example"],
        "services": [service],
        "backup": {"required": True, "method": "snapshot", "restore_tested": True},
        "rollback": {"strategy": "previous_digest", "database": "restore_from_backup"},
        "migrations": {"required": False, "reversible": True},
        "storage_budget_mib": 100,
    }


def _release(status: str = "qualified") -> dict:
    return {
        "application": "example",
        "version": "0.2.0",
        "commit_sha": "a" * 40,
        "image_digest": DIGEST,
        "migrations": {"required": True, "reversible": True},
        "rollback_version": "0.1.0",
        "status": status,
    }


def _event(**changes: object) -> dict:
    event = {
        "event_id": "evt-1",
        "type": "invoice.issued",
        "version": "1.0.0",
        "tenant_id": "school-a",
        "producer": "kora-finance",
        "idempotency_key": "evt-1",
        "occurred_at": "2026-12-11T21:00:00Z",
        "payload": {"tenant_id": "school-a"},
    }
    event.update(changes)
    return event


def _snapshot(source: str = "fixture") -> dict:
    return {
        "fixture_kind": "synthetic",
        "source": source,
        "modules": {name: [{"label": name}] for name in MODULES},
    }


class StackTests(unittest.TestCase):
    def test_example_is_admitted_with_restore_warning(self) -> None:
        payload = json.loads((ROOT / "contracts/examples/gestion-scolaire.manifest.json").read_text())
        report = validate_stack([payload])
        self.assertEqual(report["status"], "admitted_with_warnings")
        self.assertEqual(report["capacity"]["status"], "unverified")

    def test_port_and_volume_conflicts_are_refused(self) -> None:
        payload = json.loads((ROOT / "contracts/examples/port-conflict.manifest.json").read_text())
        report = validate_stack(payload)
        codes = {item["code"] for item in report["findings"]}
        self.assertEqual(report["status"], "refused")
        self.assertIn("port_conflict", codes)
        self.assertIn("volume_conflict", codes)

    def test_latest_tag_and_privileged_port_are_refused(self) -> None:
        manifest = _manifest(image="example.invalid/dsig/api:latest")
        manifest["services"][0]["ports"][0]["host"] = 80
        report = validate_stack([manifest])
        codes = {item["code"] for item in report["findings"]}
        self.assertIn("image_tag", codes)
        self.assertIn("privileged_port", codes)

    def test_missing_dependency_and_secret_environment_are_refused(self) -> None:
        manifest = _manifest(depends_on=["alpha/missing"], environment=["TOKEN=valeur-secrete"])
        report = validate_stack([manifest])
        codes = {item["code"] for item in report["findings"]}
        self.assertIn("dependency_missing", codes)
        self.assertIn("environment_value", codes)

    def test_irreversible_migration_requires_backup_restore(self) -> None:
        manifest = _manifest()
        manifest["migrations"] = {"required": True, "reversible": False}
        manifest["rollback"]["database"] = "down_revision"
        report = validate_stack([manifest])
        self.assertIn("irreversible_migration", {item["code"] for item in report["findings"]})

    def test_capacity_without_codex_provenance_is_rejected(self) -> None:
        report = validate_stack([_manifest()], {"mem_available_mib": 4096})
        self.assertEqual(report["status"], "refused")
        self.assertEqual(report["capacity"]["status"], "rejected")

    def test_declared_budget_above_measured_capacity_is_refused(self) -> None:
        capacity = {
            "provenance": "codex-measured",
            "mem_available_mib": 64,
            "measured_at": "2026-12-11T21:00:00Z",
        }
        report = validate_stack([_manifest()], capacity)
        self.assertEqual(report["capacity"]["status"], "exceeds_measured_budget")

    def test_declared_budget_within_measured_capacity_is_recorded(self) -> None:
        capacity = {
            "provenance": "codex-measured",
            "mem_available_mib": 8192,
            "measured_at": "2026-12-11T21:00:00Z",
        }
        report = validate_stack([_manifest()], capacity)
        self.assertEqual(report["status"], "admitted")
        self.assertEqual(report["capacity"]["status"], "within_measured_budget")

    def test_schema_requires_the_admission_fields(self) -> None:
        schema = json.loads((ROOT / "contracts/deployment-manifest.schema.json").read_text())
        for field in ("product_id", "services", "backup", "rollback", "migrations"):
            self.assertIn(field, schema["required"])


class ReleaseAndDeployTests(unittest.TestCase):
    def test_qualified_release_cannot_become_deployed(self) -> None:
        with self.assertRaises(ReleaseError):
            transition(_release("qualified"), "deployed")

    def test_candidate_becomes_qualified_only_with_evidence(self) -> None:
        evidence = {
            "tests": {"unit": "passed", "integration": "passed"},
            "security": {"secrets": "passed", "dependencies": "passed", "image": "passed"},
            "qualified_at": "2026-12-11T21:30:00Z",
        }
        updated = transition(_release("candidate"), "qualified", evidence)
        self.assertEqual(updated["status"], "qualified")
        with self.assertRaises(ReleaseError):
            transition(_release("candidate"), "qualified", {})

    def test_state_skip_is_refused(self) -> None:
        with self.assertRaises(ReleaseError):
            transition(_release("development"), "qualified")

    def test_dry_run_stays_local_and_unexecuted(self) -> None:
        report = prepare([_manifest()], mode="dry-run", target="local")
        self.assertFalse(report["executed"])
        self.assertFalse(report["remote_contact"])
        self.assertFalse(report["promotable"])
        capacity = {
            "provenance": "codex-measured",
            "mem_available_mib": 8192,
            "measured_at": "2026-12-11T21:00:00Z",
        }
        measured = prepare([_manifest()], capacity=capacity)
        self.assertTrue(measured["promotable"])

    def test_remote_target_and_apply_are_refused(self) -> None:
        with self.assertRaises(DeployRefused):
            prepare([_manifest()], target="ovh")
        with self.assertRaises(DeployRefused):
            prepare([_manifest()], mode="apply", target="local")

    def test_database_rollback_is_never_automatic(self) -> None:
        previous = _release("deployed")
        previous["version"] = "0.1.0"
        current = _release("deployed")
        current["migrations"] = {"required": True, "reversible": False}
        actions = {item["layer"]: item for item in plan(current, previous)["actions"]}
        self.assertFalse(actions["database"]["automatic"])
        self.assertTrue(actions["database"]["data_loss_possible"])
        current["migrations"] = {"required": True, "reversible": True}
        reversible = {item["layer"]: item for item in plan(current, previous)["actions"]}
        self.assertFalse(reversible["database"]["automatic"])
        self.assertFalse(plan(current, previous)["executed"])


class ServiceTests(unittest.TestCase):
    def test_notification_retries_then_deduplicates(self) -> None:
        transport = ScriptedTransport(failures=2)
        notifier = Notifier(transport, attempts=3)
        message = {
            "idempotency_key": "n-1",
            "channel": "email",
            "tenant_id": "school-a",
            "template_id": "invoice",
            "locale": "fr",
        }
        first = notifier.send(message)
        second = notifier.send(message)
        self.assertEqual(first["attempts"], 3)
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(transport.delivered), 1)
        message["idempotency_key"] = "n-2"
        message["channel"] = "fax"
        with self.assertRaises(NotificationError):
            notifier.send(message)

    def test_document_tenant_quota_scanner_and_presign(self) -> None:
        store = MemoryDocumentStore(quota_bytes=8, signing_key=b"cursor-test-key")
        with self.assertRaises(DocumentError):
            store.put(actor_tenant="a", tenant_id="b", key="doc", body=b"hello")
        stored = store.put(actor_tenant="a", tenant_id="a", key="doc", body=b"hello")
        self.assertEqual(stored["version"], 1)
        self.assertEqual(store.get(actor_tenant="a", tenant_id="a", key="doc"), b"hello")
        with self.assertRaises(DocumentError):
            store.put(actor_tenant="a", tenant_id="a", key="big", body=b"123456789")
        infected = MemoryDocumentStore(
            quota_bytes=32, signing_key=b"cursor-test-key", scanner=lambda _body: "infected",
        )
        with self.assertRaises(DocumentError):
            infected.put(actor_tenant="a", tenant_id="a", key="bad", body=b"x")
        url = store.presign(actor_tenant="a", tenant_id="a", key="doc", expires_at=100)
        self.assertTrue(store.verify_presign(url, now=50))
        self.assertFalse(store.verify_presign(url, now=101))

    def test_event_rejects_foreign_tenant(self) -> None:
        self.assertEqual(validate_event(_event()), [])
        leaked = _event()
        leaked["payload"] = {"tenant_id": "school-a", "foreign_tenant_ids": ["school-b"]}
        codes = {item["code"] for item in validate_event(leaked)}
        self.assertIn("tenant_leak", codes)

    def test_portfolio_has_no_unearned_score(self) -> None:
        rows = portfolio()
        self.assertEqual(len(rows), 14)
        self.assertTrue(all(row["score"] is None and row["status"] == "not_audited" for row in rows))
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
            handle.write("synthetic measured_result\n")
            path = Path(handle.name)
        with self.assertRaises(QualificationError):
            record_evidence("kora-finance", path)


class GatewayTests(unittest.TestCase):
    def test_chat_timeout_and_quota_are_not_retried(self) -> None:
        class Transport:
            def __init__(self, outcome: object) -> None:
                self.outcome = outcome
                self.calls = 0

            def __call__(self, _method: str, _path: str, _body: dict, _timeout: float) -> tuple:
                self.calls += 1
                if self.outcome == "timeout":
                    raise TimeoutError
                return self.outcome  # type: ignore[return-value]

        timeout = Transport("timeout")
        with self.assertRaises(GatewayAdapterError) as caught:
            GatewayAdapter(timeout).chat("bonjour", tenant_id="school-a", request_id="r1")
        self.assertEqual(caught.exception.code, "deadline")
        self.assertEqual(timeout.calls, 1)
        quota = Transport((429, {}, {"error": {"code": "quota_exceeded"}}))
        with self.assertRaises(GatewayAdapterError) as caught:
            GatewayAdapter(quota).chat("bonjour", tenant_id="school-a", request_id="r1")
        self.assertEqual(caught.exception.code, "quota_exceeded")
        self.assertEqual(quota.calls, 1)

    def test_idempotent_call_retries_unavailable_and_circuit_opens(self) -> None:
        steps = [
            (503, {"retry-after": "0"}, {"error": {"code": "unavailable"}}),
            (200, {}, {"text": "indigo"}),
        ]

        class Transport:
            def __init__(self) -> None:
                self.calls = 0

            def __call__(self, _method: str, _path: str, _body: dict, _timeout: float) -> tuple:
                self.calls += 1
                return steps.pop(0)

        transport = Transport()
        answer = GatewayAdapter(transport).rag_query(
            "salle", tenant_id="school-a", request_id="r2", collection="d08",
        )
        self.assertEqual(answer["text"], "indigo")
        self.assertEqual(transport.calls, 2)
        failures = [(500, {}, {"error": {"code": "upstream"}})] * 3

        class Failing:
            def __init__(self) -> None:
                self.calls = 0

            def __call__(self, _method: str, _path: str, _body: dict, _timeout: float) -> tuple:
                self.calls += 1
                return failures[0]

        failing = Failing()
        adapter = GatewayAdapter(failing, failure_threshold=3)
        for _ in range(3):
            with self.assertRaises(GatewayAdapterError):
                adapter.chat("bonjour", tenant_id="school-a", request_id="r3")
        with self.assertRaises(GatewayAdapterError) as caught:
            adapter.chat("bonjour", tenant_id="school-a", request_id="r4")
        self.assertEqual(caught.exception.code, "circuit_open")
        self.assertEqual(failing.calls, 3)


class PolicyTests(unittest.TestCase):
    def test_compose_workflow_design_and_secret_scan(self) -> None:
        compose = yaml.safe_load((ROOT / "templates/compose/saas-stack.compose.yaml").read_text())
        self.assertTrue(compose["networks"]["private"]["internal"])
        self.assertIn("mem_limit", compose["services"]["api"])
        workflow = yaml.safe_load((ROOT / "ci-cd/reusable-python.yml").read_text())
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertIn("workflow_call", workflow["on"])
        tokens = json.loads((ROOT / "templates/design/tokens.json").read_text())
        self.assertEqual(validate_tokens(tokens), [])
        css = (ROOT / "templates/design/components.css").read_text()
        for name in ("table", "filter", "search", "status", "alert", "nav"):
            self.assertIn(f".dsig-{name}", css)
        self.assertEqual(scan_tree(ROOT), [])
        with tempfile.TemporaryDirectory() as tmp:
            leaked = Path(tmp) / "leak.txt"
            leaked.write_text("-----BEGIN " + "RSA PRIVATE KEY-----\n", encoding="utf-8")
            self.assertEqual(len(scan_tree(Path(tmp))), 1)

    def test_image_publication_is_refused_and_cockpit_stays_synthetic(self) -> None:
        dockerfile = ROOT / "templates/docker/Dockerfile.api"
        plan_build = plan_image_build(dockerfile)
        self.assertFalse(plan_build["executed"])
        self.assertFalse(plan_build["published"])
        with self.assertRaises(SupplyChainError):
            plan_image_build(dockerfile, publish=True)
        page = render_html(_snapshot())
        self.assertIn("Fixture synthétique", page)
        with self.assertRaises(CockpitError):
            load_snapshot(_snapshot("vps-live"))

    def test_score_counts_only_a_real_local_image_scan(self) -> None:
        assert_score_budget()
        report = evaluate(REPO, {"passed": True, "ran": 30, "failed": 0})
        checks = {item["name"]: item for item in report["checks"]}
        self.assertTrue(checks["image_built_and_scanned"]["passed"])
        self.assertTrue(checks["trivy_executed"]["passed"])
        self.assertFalse(checks["github_actions_executed"]["passed"])
        self.assertLessEqual(report["score"], 100)
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp)
            self.assertFalse(measured_image(missing)[0])
            self.assertFalse(measured_trivy(missing)[0])
        build = json.loads((ROOT / "evidence/image-build.json").read_text())
        scan = json.loads((ROOT / "evidence/trivy-summary.json").read_text())
        self.assertEqual(build["image_id"], scan["image_id"])
        self.assertFalse(build["published"])
        self.assertEqual(scan["repo_digests"], [])
        dockerfile = (ROOT / "templates/docker/Dockerfile.api").read_text()
        self.assertIn(build["base_digest"], dockerfile)


if __name__ == "__main__":
    unittest.main()
