"""Offline unit tests of the corpus and strict benchmark scoring."""
from __future__ import annotations

import importlib.util
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "gsp_phase8b_eval", ROOT / "scripts" / "qualification" / "gsp_phase8b_eval.py",
)
assert SPEC is not None and SPEC.loader is not None
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


class BenchmarkTest(unittest.TestCase):
    def test_exact_100_disjoint_prompts_and_balanced_splits(self):
        rows = bench.load_dataset()
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({r["text"] for r in rows}), 100)
        self.assertEqual(Counter(r["split"] for r in rows), {"reference": 50, "holdout": 50})
        self.assertEqual(Counter(r["category"] for r in rows), dict.fromkeys(bench.FIELDS, 20))

    def test_financial_gold_values_match_independent_decimal_arithmetic(self):
        def as_decimal(s):
            return Decimal(s.replace(" ", "").replace(",", "."))

        for row in bench.load_dataset():
            if row["category"] != "finance":
                continue
            with self.subTest(id=row["id"]):
                ledger = row["ledger"]
                total = as_decimal(ledger["montant_total"])
                paid = as_decimal(ledger["montant_paye"])
                self.assertEqual(Decimal(row["expected"]["remaining"]), max(Decimal(0), total - paid))
                self.assertEqual(Decimal(row["expected"]["credit"]), max(Decimal(0), paid - total))

    def test_score_rejects_wrong_types_extra_fields_and_wrong_amount(self):
        exp = {"remaining": "5", "currency": "GNF"}
        self.assertTrue(bench.score(exp, {"remaining": "5", "currency": "GNF"}))
        for bad in (
            {"remaining": 5, "currency": "GNF"},
            {"remaining": "5", "currency": "XOF"},
            {"remaining": "5", "currency": "GNF", "notes": "extra"},
            {"remaining": "15", "currency": "GNF"},
            {"remaining": "5"},
        ):
            self.assertFalse(bench.score(exp, bad))

    def test_invalid_or_duplicate_model_json_rejected(self):
        for bad in (
            '{"currency":"GNF","currency":"XOF"}',
            'here {"currency":"GNF"}',
            '["GNF"]',
            'null',
        ):
            with self.assertRaises(ValueError):
                bench.decode_answer(bad)

    def test_explicit_non_default_loopback_endpoint_only(self):
        self.assertEqual(bench.isolated_url("http://127.0.0.1:21434/"), "http://127.0.0.1:21434")
        for bad in (
            "http://127.0.0.1:11434", "http://127.0.0.1", "http://example.org:21434",
            "http://localhost:21434", "http://127.0.0.1:21434/subpath",
            "http://user:pass@127.0.0.1:21434", "http://127.0.0.1:21434?q=1",
        ):
            with self.assertRaises(ValueError):
                bench.isolated_url(bad)

    def test_missing_cases_cannot_pass(self):
        row = {"category": "intent", "split": "reference", "strategy": "gsp_adapter", "latency_s": 0.1}
        results = [row | {"status": "pass"}, row | {"status": "not_executed"}]
        report = bench.summarize(results, 2)
        self.assertEqual(report["accuracy_all_cases"], 0.5)
        self.assertEqual(report["verdict"], "NO-GO")
        self.assertEqual(report["executed"], 1)
        self.assertEqual(report["by"]["strategy"]["gsp_adapter"]["not_executed"], 1)
        self.assertEqual(bench.summarize([results[0]], 2)["verdict"], "NO-GO")

    def test_raw_generation_does_not_send_expected_answer(self):
        instance = bench.LocalOllama("http://127.0.0.1:21434", "test-model", 5)
        row = bench.load_dataset()[0]
        self.assertNotIn("880000", bench.prompt(row))
        with patch.object(instance, "request", return_value={"done": True, "response": '{"foo":"bar"}'}) as f:
            self.assertEqual(instance.answer(row), {"foo": "bar"})
            path, payload = f.call_args.args
            self.assertEqual(path, "/api/generate")
            self.assertNotIn("expected", payload)
            self.assertFalse(payload["stream"])

    def test_live_modes_require_confirmation_and_explicit_endpoint(self):
        with self.assertRaises(SystemExit) as exc:
            bench.main(["--mode", "raw"])
        self.assertEqual(exc.exception.code, 2)

    def test_v7_deterministic_replays_unchanged_historical_corpus(self):
        for row in bench.load_dataset():
            with self.subTest(id=row["id"]):
                answer, strategy = bench.hybrid_answer(row, None)
                self.assertEqual(strategy, bench.strategy_for(row, "deterministic"))
                self.assertTrue(bench.score(row["expected"], answer), (row["id"], answer))
                if row["category"] == "extraction":
                    _, proof = bench.extraction_answer(row)
                    self.assertTrue(proof["human_validation_required"])
                    for spans in proof["fields"].values():
                        for span in spans:
                            self.assertEqual(row["text"][span["start"]:span["end"]], span["text"])

if __name__ == "__main__":
    unittest.main()
