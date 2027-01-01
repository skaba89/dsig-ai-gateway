import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml"))
from language_ai.reference_collection import collection_slots, glossary_slots, merge_reviewed, source_cases, DATA, _write

CASE = {"id": "fake", "topic": "navigation", "text": "Texte fictif.", "references": {}}


class ReferenceCollectionTests(unittest.TestCase):
    def test_actual_sixty_source_cases_produce_360_empty_slots(self):
        slots = collection_slots(source_cases(DATA / "corpus_fr.jsonl"))
        self.assertEqual(len(slots), 360)
        self.assertEqual(len({(r["id"], r["locale"]) for r in slots}), 360)
        for row in slots:
            self.assertEqual(row["translation"], "")
            self.assertEqual(row["status"], "UNVERIFIED_LANGUAGE")

    def test_glossary_has_six_unverified_slots_per_concept(self):
        slots = glossary_slots()
        self.assertEqual(len(slots), 144)
        self.assertEqual(len({(r["id"], r["locale"]) for r in slots}), 144)
        self.assertTrue(all(r["term"] == "" and r["status"] == "UNVERIFIED_LANGUAGE" for r in slots))

    def test_unreviewed_source_text_rejected(self):
        with self.assertRaisesRegex(ValueError, "unreviewed_slot"):
            merge_reviewed([CASE], collection_slots([CASE])[:1])

    def test_reviewed_record_structure_is_compatible_but_not_qualification(self):
        row = collection_slots([CASE])[0]
        row.update(translation="FAKE-TEST-REFERENCE", author_id="a", reviewer_id="b",
                   evidence="test-only", rights_evidence="test-only", variant="test-only",
                   status="HUMAN_REVIEWED")
        merged = merge_reviewed([CASE], [row])
        self.assertEqual(merged[0]["references"][row["locale"]]["approved_by"], "b")
        self.assertEqual(CASE["references"], {})
        for changed, value in [
            ("reviewer_id", "A"), ("source_sha256", "invalid"), ("rights_evidence", ""),
            ("locale", "mlq-Latn"), ("translation", CASE["text"]), ("variant", ""),
            ("required", "not-a-list"),
        ]:
            with self.subTest(field=changed), self.assertRaises(ValueError):
                invalid = copy.deepcopy(row)
                invalid[changed] = value
                merge_reviewed([CASE], [invalid])
        with self.assertRaisesRegex(ValueError, "unknown_or_duplicate_slot"):
            merge_reviewed([CASE], [row, row])

    def test_private_review_file_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "private.jsonl"
            _write(path, [CASE])
            with self.assertRaises(FileExistsError):
                _write(path, [])


if __name__ == "__main__":
    unittest.main()
