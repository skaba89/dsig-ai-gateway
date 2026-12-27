"""Tests synthétiques du seuil strict et vérification des mesures fixes archivées."""
import json
import unittest
from pathlib import Path

import analyse
import cout_fixe
import run


def paired(after):
    plan = {"tasks": sorted(analyse.TASKS), "arms": list(analyse.TARGET), "reps": 3}
    rows = []
    for rep in range(plan["reps"]):
        for task in plan["tasks"]:
            for arm, n in zip(plan["arms"], (100, after), strict=True):
                counts = dict(input_tokens=n - 1, output_tokens=1,
                              cache_creation_input_tokens=0, cache_read_input_tokens=0)
                rows.append(dict(task=task, rep=rep, arm=arm, tokens=counts, tokens_processed=n,
                                 success=True, stop="success"))
    return dict(plan=plan, baseline="a" * 40, rows=rows)


class Targets(unittest.TestCase):
    def test_strict_boundary(self):
        for after, expected in ((49, "GO"), (50, "NO-GO"), (51, "NO-GO")):
            self.assertEqual(analyse.target_verdict(paired(after)), expected)

    def test_quality_loss_and_incomplete_calls(self):
        for field, value in (("success", False), ("stop", "error_max_turns")):
            data = paired(20)
            data["rows"][1][field] = value
            self.assertEqual(analyse.target_verdict(data), "NO-GO")

    def test_uncertain_savings(self):
        data = paired(20)
        for row in data["rows"][1:9:2]:
            row["tokens_processed"] = 95
            row["tokens"]["input_tokens"] = 94
        self.assertEqual(analyse.target_verdict(data), "NO-GO")

    def test_missing_evidence(self):
        for field in ("plan", "baseline"):
            data = paired(20)
            del data[field]
            self.assertEqual(analyse.target_verdict(data), "INCOMPLET")
        data = paired(20)
        del data["rows"][0]["tokens"]
        self.assertEqual(analyse.target_verdict(data), "INCOMPLET")

    def test_profile_is_opt_in(self):
        self.assertNotIn("essentiel", run.DEFAULT_ARMS)
        self.assertFalse(run.ARMS["essentiel"]["module"])
        self.assertEqual(run.ARMS["essentiel"]["flags"], ["--strict-mcp-config", "--disable-slash-commands"])
        self.assertEqual(analyse.TASKS, set(run.TASKS))

    def test_archives_are_not_task_evidence(self):
        results = Path(__file__).resolve().parents[1] / "results"
        with (results / "cout-fixe.jsonl").open(encoding="utf-8") as lines:
            rows = list(cout_fixe.compare(lines))
        self.assertEqual(len(rows), 3)
        for path in results.glob("bench-*.json"):
            self.assertEqual(analyse.target_verdict(json.loads(path.read_text("utf-8"))), "INCOMPLET")

    def test_missing_or_duplicate_fixed_measurement(self):
        row = dict(configuration="actuelle", modele="fixture", tokens_entree=100)
        for batch in ([], [row], [row, row], [dict(row, tokens_entree=None)]):
            with self.assertRaises(ValueError):
                list(cout_fixe.compare(map(json.dumps, batch)))
