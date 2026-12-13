import unittest

from delivery import summary

PULLS = [
    {"state": "MERGED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": "2026-12-13T09:00:00Z"},
    {"state": "MERGED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": "2026-12-13T11:00:00Z"},
    {"state": "CLOSED", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": None},
    {"state": "OPEN", "createdAt": "2026-12-13T08:00:00Z", "mergedAt": None},
]


def job(hour, branch, conclusion, event="pull_request"):
    return {"event": event, "conclusion": conclusion, "createdAt": f"2026-12-13T{hour:02}:00:00Z",
            "headBranch": branch, "workflowName": "ci"}


class Delivery(unittest.TestCase):
    def test_first_attempt_is_what_counts(self):
        # Ordre inversé, comme GitHub : la reprise verte ne doit pas effacer le premier échec.
        runs = [job(12, "c", ""), job(11, "b", "cancelled"), job(10, "a", "success"), job(9, "a", "failure"),
                job(9, "b", "success"), job(8, "main", "failure", "push")]
        found = summary(PULLS, runs)
        self.assertEqual(found["pr"], {"fusionnees": 2, "ouvertes": 1, "fermees_sans_fusion": 1,
                                       "delai_median_h": 2.0})
        self.assertEqual(found["ci_premier_passage"], {"total": 2, "reussis": 1, "taux": 0.5,
                                                       "echecs_par_workflow": {"ci": 1}})

    def test_no_data_gives_no_number(self):
        found = summary([], [])
        self.assertIsNone(found["pr"]["delai_median_h"])
        self.assertIsNone(found["ci_premier_passage"]["taux"])


if __name__ == "__main__":
    unittest.main()
