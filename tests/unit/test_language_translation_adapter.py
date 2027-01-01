"""Regression guards: synthetic test artifacts and backends, never real models."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))

from language_ai.registry import GateRefused, Registry, RegistryError  # noqa: E402
from language_ai.translation_adapter import TranslationError, translate_local  # noqa: E402

CONTENT = b"synthetic inert fixture, not model weights"
OK = {"status": "approved", "reviewer": "test-only", "date": "2027-01-01", "evidence": "fixture"}
NO = {"status": "pending", "reviewer": "", "date": "", "evidence": ""}


def component(kind, licence="Apache-2.0"):
    return {
        "kind": kind, "name": "fixture", "licence": licence,
        "evidence_url": "https://example.invalid/test", "checked_on": "2027-01-01",
    }


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.artifact = self.root / "weights.safetensors"
        self.artifact.write_bytes(CONTENT)
        self.backend = Mock(return_value="fixture 30")
        self.registry = self.make_registry()

    def make_registry(self, **changes):
        model = {
            "model_id": "synthetic", "task": "translate", "source_url": "https://huggingface.co/test/fixture",
            "revision": "a"*40, "locales": ["sus-Latn"], "generic_codes": ["ful"],
            "artifacts": [{"path": self.artifact.name, "size": len(CONTENT),
                           "sha256": hashlib.sha256(CONTENT).hexdigest()}],
            "components": [component(kind) for kind in ("weights", "training_data", "voice", "outputs", "code")],
            "reviews": {"legal": OK, "technical": NO, "linguistic": NO},
            "availability": "available", "notes": "Synthetic fixture only; no real licence assertion.",
        } | changes
        data = self.root / "test-registry.json"
        data.write_text(json.dumps({"schema_version": 1, "models": [model]}), encoding="utf-8")
        return Registry.load(data)

    def invoke(self, **changes):
        args = {"registry": self.registry, "model_id": "synthetic", "artifact_root": self.root,
                "text": "Vitesse 30", "target_locale": "sus-Latn", "backend": self.backend} | changes
        return translate_local(**args)

    def test_success_is_candidate_not_qualified(self):
        result = self.invoke()
        self.assertTrue(result.linguistic_review_required)
        self.assertEqual(result.revision, "a"*40)
        self.backend.assert_called_once()

    def test_noncommercial_weights_and_missing_review_block_before_backend(self):
        for changes in [
            {"components": [component("weights", "CC-BY-NC-4.0"), component("voice")]},
            {"reviews": {"legal": NO, "technical": NO, "linguistic": NO}},
            {"availability": "revoked"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(GateRefused):
                self.invoke(registry=self.make_registry(**changes))
        self.backend.assert_not_called()

    def test_no_dialect_fallback(self):
        with self.assertRaises(GateRefused):
            self.invoke(target_locale="fuf-Latn")
        self.backend.assert_not_called()

    def test_wrong_task(self):
        with self.assertRaisesRegex(RegistryError, "task_mismatch"):
            self.invoke(registry=self.make_registry(task="tts"))
        self.backend.assert_not_called()

    def test_modified_artifact_blocks_before_backend(self):
        self.artifact.write_bytes(CONTENT[::-1])
        with self.assertRaisesRegex(RegistryError, "sha256_mismatch"):
            self.invoke()
        self.backend.assert_not_called()

    def test_missing_artifact_blocks_before_backend(self):
        self.artifact.unlink()
        with self.assertRaises(RegistryError):
            self.invoke()
        self.backend.assert_not_called()

    def test_shipped_models_block_without_calling_backend(self):
        registry = Registry.load()
        models = [model for model in registry if model.task == "translate"]
        self.assertTrue(models, "expected inventoried candidates")
        for model in models:
            for locale in registry.locales - {"fra-Latn"}:
                with self.subTest(model=model.model_id, locale=locale), self.assertRaises(GateRefused):
                    self.invoke(registry=registry, model_id=model.model_id, target_locale=locale)
        self.backend.assert_not_called()

    def test_backend_errors_are_redacted(self):
        self.backend.side_effect = RuntimeError("private input that must not leak")
        with self.assertRaisesRegex(TranslationError, "^backend_failure$"):
            self.invoke()

    def test_late_output_is_discarded(self):
        with patch("language_ai.translation_adapter.time.monotonic", side_effect=[1., 3.]):
            with self.assertRaisesRegex(TranslationError, "^timeout$"):
                self.invoke(timeout_s=1.)

    def test_bad_timeouts(self):
        for invalid in [0, -1, 301, float("nan"), float("inf")]:
            with self.subTest(invalid=invalid), self.assertRaisesRegex(TranslationError, "^invalid_timeout$"):
                self.invoke(timeout_s=invalid)
        self.backend.assert_not_called()

    def test_critical_numbers_are_preserved(self):
        self.backend.return_value = "fixture 40"
        with self.assertRaisesRegex(TranslationError, "numbers_changed"):
            self.invoke(text="Vitesse 30")

    def test_exact_scope_and_direction(self):
        with self.assertRaisesRegex(TranslationError, "unsupported_translation_direction"):
            self.invoke(source_locale="fuf-Latn")
        self.backend.assert_not_called()

    def test_required_terms(self):
        with self.assertRaisesRegex(TranslationError, "critical_term_missing"):
            self.invoke(required_terms=("gauche",))

    def test_invalid_texts(self):
        for invalid in ("", "  ", "x"*4001, "nul\x00", "\ud800"):
            with self.subTest(invalid=repr(invalid)), self.assertRaisesRegex(TranslationError, "invalid_text"):
                self.invoke(text=invalid)
        self.backend.assert_not_called()



if __name__ == "__main__":
    unittest.main()
