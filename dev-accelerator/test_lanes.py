import json
import os
import tempfile
import unittest
from pathlib import Path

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

    def test_conflicts(self):
        cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as temp:
            os.chdir(temp)
            try:
                lanes.git("init", "-q", "-b", "base")
                lanes.git("config", "user.email", "test@example.invalid")
                lanes.git("config", "user.name", "test")
                lanes.git("config", "commit.gpgsign", "false")
                lines = [f"{i}\n" for i in range(20)]

                def commit(branch, changes):
                    lanes.git("checkout", "-q", "-B", branch, "base")
                    for name, (index, text) in changes.items():
                        body = "".join(lines[:index] + [text] + lines[index + 1:])
                        Path(name).write_text(body, encoding="utf8")
                    lanes.git("add", "-A")
                    lanes.git("commit", "-qm", branch)

                lanes.git("commit", "-q", "--allow-empty", "-m", "vide")
                commit("base", {"é a.txt": (0, "0\n"), "b.txt": (0, "0\n")})
                commit("un", {"é a.txt": (0, "un\n"), "b.txt": (0, "un\n")})
                commit("deux", {"é a.txt": (0, "deux\n"), "b.txt": (19, "deux\n")})
                before = lanes.git("status", "--porcelain"), lanes.git("rev-parse", "HEAD")
                found, = lanes.conflicts(["un", "deux"], "base")
                self.assertEqual((found["conflicts"], found["shared"]), (["é a.txt"], ["b.txt"]))
                self.assertEqual((lanes.git("status", "--porcelain"), lanes.git("rev-parse", "HEAD")), before)
                with self.assertRaises(ValueError):
                    lanes.conflicts(["un"], "base")
            finally:
                os.chdir(cwd)
