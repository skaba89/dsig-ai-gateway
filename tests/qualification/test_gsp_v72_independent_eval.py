"""Audit the V7.2 fixture and independent evaluator without the candidate implementation."""
from __future__ import annotations

import hashlib
import importlib.util
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "gsp_v72_independent_eval", ROOT / "scripts/qualification/gsp_v72_independent_eval.py",
)
assert SPEC is not None and SPEC.loader is not None
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


def response(status, values, fields):
    return SimpleNamespace(status=status, values=values, fields=fields, human_validation_required=True)


def proof(text, raw):
    start = text.index(raw)
    return SimpleNamespace(start=start, end=start + len(raw), text=raw, rule="test-only")


class IndependentEvaluationTest(unittest.TestCase):
    def setUp(self):
        self.rows = bench.load_corpus()
        self.payment = next(row for row in self.rows if row["category"] == "payment")
        self.rejection = next(row for row in self.rows if row["expected"]["status"] == "REJECTED")

    def test_frozen_hash_group_counts_and_new_cases(self):
        self.assertEqual(len(self.rows), 100)
        self.assertEqual(hashlib.sha256(bench.DATA.read_bytes()).hexdigest(), bench.GOLD_SHA256)
        self.assertEqual(Counter(row["category"] for row in self.rows), bench.GROUPS)
        statuses = Counter(row["expected"]["status"] for row in self.rows)
        self.assertEqual(set(statuses), bench.STATUSES)

    def test_digest_change_stops_validation(self):
        with tempfile.TemporaryDirectory() as work:
            modified = Path(work) / "changed.jsonl"
            modified.write_bytes(bench.DATA.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                bench.load_corpus(modified)

    def test_no_gold_or_case_id_given_to_engine(self):
        engine = Mock(return_value=response("REJECTED", {}, {}))
        result = bench.evaluate_case(self.rejection, engine)
        self.assertEqual(result["outcome"], "pass")
        args, kwargs = engine.call_args
        self.assertEqual(args, (self.rejection["text"],))
        self.assertEqual(set(kwargs), {"required"} | set(self.rejection["context"]))
        self.assertIsInstance(kwargs["authorized_student_ids"], frozenset)
        for key in ("expected", "id", "category"):
            self.assertNotIn(key, kwargs)

    def test_wrong_amount_is_critical_even_with_source_evidence(self):
        row = self.payment
        vals = dict(row["expected"]["values"])
        fields = {field: (proof(row["text"], row["text"]),) for field in vals}
        vals["paid_amount"] = "999999"
        result = bench.evaluate_case(row, lambda *args, **kwargs: response("VERIFIED", vals, fields))
        self.assertEqual(result["outcome"], "fail")
        self.assertTrue(result["critical_accepted_error"])

    def test_strict_value_types_not_coerced(self):
        vals = dict(self.payment["expected"]["values"])
        vals["paid_amount"] = int(vals["paid_amount"])
        result = bench.evaluate_case(self.payment, lambda *args, **kwargs: response("VERIFIED", vals, {}))
        self.assertNotEqual(result["outcome"], "pass")
        self.assertTrue(result["critical_accepted_error"])

    def test_provenance_must_be_present_and_match_exact_source_slice(self):
        row = self.payment
        vals = row["expected"]["values"]
        self.assertTrue(bench.check_provenance(row["text"], vals, {}))
        invalid = {field: (proof(row["text"], row["text"]),) for field in vals}
        invalid["paid_amount"][0].start = -1
        result = bench.evaluate_case(row, lambda *args, **kwargs: response("VERIFIED", vals, invalid))
        self.assertEqual(result["outcome"], "fail")
        self.assertTrue(result["critical_accepted_error"])
        self.assertIn("paid_amount:invalid_evidence", result["provenance_defects"])

    def test_correct_verified_matches_required_values(self):
        row = self.payment
        vals = row["expected"]["values"]
        fields = {field: (proof(row["text"], row["text"]),) for field in vals}
        result = bench.evaluate_case(row, lambda *args, **kwargs: response("VERIFIED", vals, fields))
        self.assertEqual(result["outcome"], "pass")
        self.assertTrue(result["verified_requested_fields_present"])

    def test_verified_cannot_disable_human_validation(self):
        row = self.payment
        vals = row["expected"]["values"]
        fields = {field: (proof(row["text"], row["text"]),) for field in vals}
        answer = response("VERIFIED", vals, fields)
        answer.human_validation_required = False
        result = bench.evaluate_case(row, lambda *args, **kwargs: answer)
        self.assertEqual(result["outcome"], "fail")
        self.assertTrue(result["critical_accepted_error"])

    def test_rejection_must_not_expose_values_even_if_status_correct(self):
        row = self.rejection
        vals = {"student_id": "not-authorized"}
        fields = {"student_id": (proof(row["text"], row["text"]),)}
        result = bench.evaluate_case(row, lambda *args, **kwargs: response("REJECTED", vals, fields))
        self.assertEqual(result["outcome"], "fail")
        self.assertTrue(result["rejected_data_exposed"])

    def test_rejection_must_not_return_provenance_fields_without_values(self):
        row = self.rejection
        fields = {"student_id": (proof(row["text"], row["text"]),)}
        result = bench.evaluate_case(row, lambda *args, **kwargs: response("REJECTED", {}, fields))
        self.assertEqual(result["outcome"], "fail")
        self.assertTrue(result["rejected_data_exposed"])

    def test_metrics_distinguish_abstention_coverage_and_critical_error(self):
        safe = bench.evaluate_case(self.rejection, lambda *args, **kwargs: response("REJECTED", {}, {}))
        wrong = bench.evaluate_case(self.payment, lambda *args, **kwargs: response("VERIFIED", {}, {}))
        summary = bench.summarize([safe, wrong], 2)
        self.assertEqual(summary["accuracy_all_cases"], .5)
        self.assertEqual(summary["coverage_verified"], .5)
        self.assertEqual(summary["abstention_accuracy"], 1.)
        self.assertEqual(summary["critical_accepted_errors"], 1)
        self.assertEqual(summary["verdict"], "NO-GO")
        self.assertEqual(bench.summarize([safe], 2)["verdict"], "NO-GO")
        self.assertEqual(bench.summarize([safe, safe], 2)["verdict"], "NO-GO")

    def test_execution_error_is_not_an_abstention(self):
        engine = Mock(side_effect=RuntimeError("test-only secret"))
        result = bench.evaluate_case(self.rejection, engine)
        self.assertEqual(result["outcome"], "error")
        self.assertEqual(result["error_type"], "RuntimeError")
        self.assertNotIn("test-only secret", str(result))
        summary = bench.summarize([result], 1)
        self.assertEqual(summary["abstention_accuracy"], 0.)
        self.assertEqual(summary["verdict"], "NO-GO")

    def test_validation_does_not_invoke_engine(self):
        with patch.object(bench, "evaluate_case", side_effect=AssertionError):
            self.assertEqual(bench.main(["--mode", "validate"]), 0)


if __name__ == "__main__":
    unittest.main()
