import json
import unittest

import lanes


class Ownership(unittest.TestCase):
    def test_manifest(self):
        plan = json.loads((lanes.HERE / "owners.json").read_text())
        lanes.validate(plan)
        with self.assertRaises(ValueError):
            lanes.validate({**plan, "clone": plan["skills"]})
        with self.assertRaises(ValueError):
            lanes.validate({"loop": {"needs": ["loop"], "files": []}})

    def test_diff(self):
        lanes.check(["x"], ["x", "y"])
        for paths in ([], ["app/gateway/main.py"]):
            with self.assertRaises(ValueError):
                lanes.check(paths, ["x"])
