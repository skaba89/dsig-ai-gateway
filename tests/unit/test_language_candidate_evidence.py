import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))
from language_ai.candidate_evidence import DATA, load_inventory, report


class CandidateEvidenceTests(unittest.TestCase):
    def test_actual_inventory_is_discovery_only(self):
        result = report(load_inventory())
        self.assertGreaterEqual(result["candidates"], 7)
        self.assertEqual(result["commercially_authorized"], 0)
        self.assertTrue(result["exact_locale_claims"]["sus-Latn"])
        self.assertTrue(result["exact_locale_claims"]["fuf-Latn"])
        self.assertFalse(result["exact_locale_claims"]["emk-Latn"])

    def test_upstream_restrictions_are_not_ignored(self):
        entries = {item["id"]: item for item in load_inventory()}
        for key in ("simba-m", "simba-s"):
            self.assertEqual(entries[key]["status"], "RESEARCH_RESTRICTED")
            self.assertIn("noncommercial_base_model", entries[key]["blockers"])

    def test_inventory_rejects_untrusted_approval_or_evidence(self):
        for field, value in [
            ("status", "COMMERCIAL_ALLOWED_VERIFIED"),
            ("locales", ["mlq-Latn"]),
            ("source", "https://huggingface.co.evil.example/model"),
            ("blockers", []),
            ("declared_licence", "CC-BY-NC-4.0"),
        ]:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                raw = json.loads((DATA / "candidate_evidence_phase2.json").read_text(encoding="utf-8"))
                raw["candidates"][0][field] = value
                path = Path(temporary) / "invalid.json"
                path.write_text(json.dumps(raw), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_inventory(path)


if __name__ == "__main__":
    unittest.main()
