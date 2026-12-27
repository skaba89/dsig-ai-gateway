import json
import unittest

import ci_holdout as replay


class HoldoutTests(unittest.TestCase):
    def test_inventory(self):
        rows = json.loads(replay.CASES.read_text())
        replay.validate(rows, set())
        with self.assertRaises(ValueError):
            replay.validate(rows[:-1], set())
        with self.assertRaises(ValueError):
            replay.validate(rows, {rows[0]["job"]})
        rows[-1]["job"] = rows[0]["job"]
        with self.assertRaises(ValueError):
            replay.validate(rows, set())

    def test_integrity(self):
        self.assertEqual(replay.normalize(b"\xef\xbb\xbfabc\r\n"), "abc")
        row = dict(job=1, expected="test", sha256=replay.digest("abc"))
        with self.assertRaises(ValueError):
            replay.evaluate([row], lambda _: b"ab", self.fail)

    def test_errors_without_excerpts(self):
        rows = [dict(job=i, expected=e, sha256=replay.digest("private"))
                for i, e in enumerate(("success", "test"), 1)]
        answers = iter([dict(failed=True, cause="reseau"), dict(failed=False)])
        report = replay.evaluate(rows, lambda _: b"private", lambda _: next(answers))
        self.assertEqual(report["correct"], 0)
        for key in ("false_alerts", "missed", "false_network"):
            self.assertEqual(report[key], 1)
        self.assertNotIn("private", json.dumps(report))
