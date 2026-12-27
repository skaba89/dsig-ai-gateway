import json
import unittest
from unittest.mock import patch

from delivery import summary, workflow_runs

PULLS = [
    {"number": 1, "state": "MERGED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": "2026-12-13T09:00:00Z"},
    {"number": 2, "state": "MERGED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": "2026-12-13T11:00:00Z"},
    {"number": 3, "state": "CLOSED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": None},
    {"number": 4, "state": "OPEN", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": None},
]


def job(run_number, pr, conclusion, event="pull_request", **overrides):
    data = {"event": event, "conclusion": conclusion, "id": run_number + 100, "run_number": run_number,
            "name": "ci", "head_branch": "shared", "workflow_id": 88, "run_attempt": 1,
            "pull_requests": [{"number": pr}]}
    return {**data, **overrides}


class Delivery(unittest.TestCase):
    def test_first_attempt_is_what_counts(self):
        # La branche est recyclée. L'ordre inversé du flux ne doit pas masquer le premier échec.
        runs = [job(12, 3, None), job(11, 2, "cancelled"), job(10, 1, "success"), job(9, 1, "failure"),
                job(8, 2, "success"), job(7, 1, "failure", "push")]
        found = summary(PULLS, runs)
        self.assertEqual(found["pr"], {"fusionnees": 2, "ouvertes": 1, "fermees_sans_fusion": 1,
                                       "delai_median_h": 2.0})
        self.assertEqual(found["ci_premier_passage"], {
            "total": 2, "reussis": 1, "taux": 0.5, "echecs_par_workflow": {"ci": 1},
            "sans_conclusion_exploitable": 1, "executions_sans_lien": 0})

    def test_no_data_gives_no_number(self):
        found = summary([], [])
        self.assertIsNone(found["pr"]["delai_median_h"])
        self.assertIsNone(found["ci_premier_passage"]["taux"])

    def test_workflow_ids_and_cohort(self):
        runs = [job(7, 1, "success"), job(4, 1, "timed_out", workflow_id=99), job(1, 50, "failure")]
        ci = summary(PULLS, runs)["ci_premier_passage"]
        self.assertEqual((ci["total"], ci["taux"]), (2, 0.5))

    def test_cancelled_first_run_never_replaced(self):
        for conclusion in ("cancelled", None, "skipped"):
            ci = summary(PULLS, [job(1, 1, conclusion), job(2, 1, "success")])["ci_premier_passage"]
            self.assertEqual(ci["sans_conclusion_exploitable"], 1)
            self.assertIsNone(ci["taux"])

    def test_ambiguous_or_missing_links(self):
        runs = [job(1, 1, "success"), job(2, 2, "failure", pull_requests=[]),
                job(3, 3, "failure", pull_requests=[{"number": 3}, {"number": 4}])]
        ci = summary(PULLS, runs)["ci_premier_passage"]
        self.assertEqual(ci["executions_sans_lien"], 2)
        self.assertIsNone(ci["taux"])

    def test_missing_attempt_does_not_count_as_green(self):
        ci = summary(PULLS, [job(2, 1, "success", run_attempt=None)])["ci_premier_passage"]
        self.assertEqual(ci["reussis"], 0)
        self.assertIsNone(ci["taux"])

    def test_rerun_fetches_only_original_attempt_of_first_run(self):
        runs = [job(10, 1, "success", run_attempt=2), job(9, 1, "success", run_attempt=3)]
        response = json.dumps({"id": 109, "run_attempt": 1, "conclusion": "failure"})
        with patch("delivery.run", return_value=response) as command:
            ci = summary(PULLS, runs, "org/project")["ci_premier_passage"]
        command.assert_called_once_with("gh", "api", "repos/org/project/actions/runs/109/attempts/1")
        self.assertEqual(ci["taux"], 0.0)

    def test_bad_attempt_response_fails(self):
        runs = [job(9, 1, "success", run_attempt=2)]
        with patch("delivery.run", return_value=json.dumps(runs[0])), self.assertRaises(ValueError):
            summary(PULLS, runs, "org/project")
        with patch("delivery.run", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            summary(PULLS, runs, "org/project")

    def test_missing_or_duplicate_page_entries(self):
        item = job(1, 1, "success")
        for batch in ([item], [item, item]):
            response = json.dumps({"total_count": 2, "workflow_runs": batch})
            with patch("delivery.run", return_value=response), self.assertRaises(ValueError):
                workflow_runs("org/project", "2026-12-01")

    def test_pagination_and_truncation(self):
        full = json.dumps({"total_count": 101, "workflow_runs": [job(i, 1, "success") for i in range(100)]})
        last = json.dumps({"total_count": 101, "workflow_runs": [job(101, 2, "failure")]})
        with patch("delivery.run", side_effect=[full, last]) as command:
            runs = workflow_runs("org/project", "2026-12-01")
            self.assertEqual(len(runs), 101)
            self.assertIn("page=2", command.call_args.args[2])
        pages = [json.dumps({"total_count": 1234, "workflow_runs": [
            job(i, 1, "success") for i in range(start, start + 100)]}) for start in range(0, 1000, 100)]
        with patch("delivery.run", side_effect=pages) as command:
            runs = workflow_runs("org/project", "2026-12-01")
            self.assertEqual(command.call_count, 10)
            self.assertEqual(len(runs), 1000)
        with patch("delivery.run") as command:
            ci = summary(PULLS, runs, "org/project", truncated=True)["ci_premier_passage"]
            self.assertTrue(all(value is None for value in ci.values()))
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
