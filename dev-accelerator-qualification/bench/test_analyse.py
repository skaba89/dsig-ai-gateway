"""Contrôles hors ligne. Aucune exécution d'assistant."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import analyse
import run


def sample():
    return {
        "client": "fixture",
        "model": "fixture",
        "rows": [
            dict(task="test", rep=rep, arm=arm, tokens_processed=n, success=True)
            for rep in range(2)
            for arm, n in [("profil_mcp", 100), ("profil_mcp+module", 70)]
        ],
    }


class Qualification(unittest.TestCase):
    def invoke(self, data, *flags):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bench.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            output = io.StringIO()
            with (
                patch.object(sys, "argv", ["analyse", str(path), *flags]),
                redirect_stdout(output),
                redirect_stderr(io.StringIO()),
            ):
                return analyse.main(), output.getvalue()

    def test_strict_threshold_and_optional_cost(self):
        code, result = self.invoke(sample(), "--require-gain")
        self.assertEqual(code, 0)
        self.assertIn("+30.0%", result)
        self.assertIn("0/2", result)
        self.assertIn("| ND |", result)

    def test_success_loss_even_with_equal_success_totals(self):
        data = sample()
        data["rows"][0]["success"] = data["rows"][3]["success"] = False
        code, result = self.invoke(data, "--require-gain")
        self.assertEqual(code, 1)
        self.assertIn("2/2 | 1 | NO-GO", result)

    def test_confidence_interval_includes_zero(self):
        data = sample()
        data["rows"][1]["tokens_processed"] = 1
        data["rows"][3]["tokens_processed"] = 105
        self.assertEqual(self.invoke(data, "--require-gain")[0], 1)

    def test_no_success_is_no_gain(self):
        data = sample()
        for row in data["rows"]:
            row["success"] = False
        self.assertEqual(self.invoke(data, "--require-gain")[0], 1)

    def test_invalid_and_missing_tokens(self):
        for value in (None, 0, -1, True, 2.5):
            data = sample()
            data["rows"][1]["tokens_processed"] = value
            code, result = self.invoke(data)
            self.assertEqual(code, 2)
            self.assertIn("1/2 | 0 | INCOMPLET", result)

    def test_duplicate_and_missing_pairs(self):
        for rows in ([], sample()["rows"][:-1], sample()["rows"] * 2, sample()["rows"][2:]):
            with self.assertRaises(ValueError):
                analyse.index_trials({"rows": rows})

    def test_interrupted_after_complete_repetition(self):
        data = sample()
        data["plan"] = {"arms": ["profil_mcp", "profil_mcp+module"], "tasks": ["test"], "reps": 3}
        self.assertEqual(self.invoke(data)[0], 2)

    def test_usage_fields(self):
        for usage in (None, {}, {"input_tokens": 0}):
            self.assertIsNone(run.token_counts(usage))
        counts = dict(
            input_tokens=2, output_tokens=1, cache_creation_input_tokens=0, cache_read_input_tokens=4
        )
        self.assertEqual(run.token_counts(counts), counts)
        with self.assertRaises(ValueError):
            analyse.metric({"tokens": counts, "tokens_processed": 8}, "tokens_processed")

    def test_feature_rejects_modified_tests(self):
        with patch.object(run, "tests_untouched", return_value=False):
            self.assertFalse(run.check_feature(Path("unused"), ""))

    def test_git_failure_is_not_clean(self):
        with patch.object(run, "sh") as command:
            command.return_value.returncode = 1
            command.return_value.stdout = ""
            self.assertFalse(run.tests_untouched(Path("unused")))

    def test_archived_evidence(self):
        results = Path(__file__).resolve().parents[1] / "results"
        for name, verdicts in (
            ("haiku", ["GO", "NO-GO"]),
            ("sonnet", ["GO", "NO-GO"]),
            ("sonnet-corrige", ["NO-GO"]),
        ):
            data = json.loads((results / f"bench-{name}.json").read_text(encoding="utf-8"))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(analyse.report(data), verdicts)
