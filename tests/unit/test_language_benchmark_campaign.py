"""P06 real gate tests. Fake bytes and engines are fixtures, never model evidence."""
from __future__ import annotations

import hashlib
import tempfile
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))

from language_ai import benchmark_campaign as campaign  # noqa: E402
from language_ai import bench  # noqa: E402
from language_ai.registry import Artifact, Component, Registry, Review  # noqa: E402


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry.load()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.weights = Path(self.tmp.name) / "weights"

    def approved_fixture_registry(self):
        original = next(m for m in self.registry if m.task == "translate")
        raw = b"synthetic non-model bytes"
        model = replace(original, locales=("sus-Latn",),
                        components=(Component("weights", "fixture", "MIT", "https://example.invalid", "2027-01-01"),),
                        artifacts=(Artifact("fixture.gguf", hashlib.sha256(raw).hexdigest(), len(raw)),),
                        reviews={**original.reviews, "legal": Review("approved", "fixture", "2027-01-01", "fixture")})
        root = self.weights / model.model_id
        root.mkdir(parents=True)
        (root / "fixture.gguf").write_bytes(raw)
        return Registry([model], self.registry.locales), model

    def test_current_registry_complete_matrix_never_executes(self):
        with patch.object(campaign, "verify_artifacts", side_effect=AssertionError("license before files")):
            report = campaign.inventory(self.registry, self.weights)
        self.assertEqual(len(report["rows"]), 18)
        self.assertEqual(report["models_executed"], 0)
        self.assertEqual(report["languages_qualified"], 0)
        self.assertTrue(all(r["verdict"] == "NOT_RUN" for r in report["rows"]))
        self.assertFalse(self.weights.exists())

    def test_missing_or_unknown_model_blocked(self):
        self.assertEqual(campaign.prerequisite(self.registry, "not-found", "sus-Latn", self.weights)["status"],
                         "BLOCKED_REGISTRY")

    def test_validated_artifact_is_readiness_only_then_corruption_blocks(self):
        registry, model = self.approved_fixture_registry()
        before = campaign.prerequisite(registry, model.model_id, "sus-Latn", self.weights)
        self.assertEqual(before["status"], "READY_FOR_ADAPTER")
        self.assertEqual(before["verdict"], "NOT_RUN")
        (self.weights / model.model_id / "fixture.gguf").write_bytes(b"tampered")
        self.assertEqual(campaign.prerequisite(registry, model.model_id, "sus-Latn", self.weights)["status"],
                         "BLOCKED_ARTIFACT")

    def test_fixture_adapter_and_incorrect_identity_refused(self):
        registry, model = self.approved_fixture_registry()
        out = self.weights.parent / "run.jsonl"
        for engine in (bench.FIXTURE, bench.Engine("wrong", model.revision, "model", bench.FIXTURE.run)):
            report = campaign.run_translation(registry, model.model_id, "sus-Latn", self.weights, engine,
                                              Path("missing"), out, memory_mib=1, disk_mib=1)
            self.assertEqual(report["status"], "BLOCKED_ADAPTER")
            self.assertFalse(out.exists())

    def test_resource_failure_never_calls_engine(self):
        registry, model = self.approved_fixture_registry()
        engine = bench.Engine(model.model_id, model.revision, "model", lambda *_: self.fail("unexpected inference"))
        with patch.object(bench, "preflight", return_value=["memory_low"]):
            report = campaign.run_translation(registry, model.model_id, "sus-Latn", self.weights, engine,
                                              Path("missing"), self.weights.parent / "run.jsonl",
                                              memory_mib=1, disk_mib=1)
        self.assertEqual(report["status"], "BLOCKED_RESOURCE")


if __name__ == "__main__":
    unittest.main()
