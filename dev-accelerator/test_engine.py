import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine


class TestEngine(unittest.TestCase):
    def test_context(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path.cwd()
            os.chdir(temp)
            try:
                engine.run("git", "init")
                for name in ("app/a.py", "docs/secrets.md", "app/node_modules/x.ts", "app/generated.py",
                             "app/.cache/x.py", "app/key.py", "app/untracked.py"):
                    p = Path(name)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("élément " + name, encoding="utf8")
                Path("app/a.py").write_text("élément\nélément\npassword = 'élément'\n", encoding="utf8")
                engine.run("git", "add", "app", "docs", ":!app/untracked.py")
                expected = "app/a.py:1:élément\n"
                self.assertEqual(engine.context("élément"), expected)
                self.assertEqual(engine.context("élément", len(expected.encode()) - 1), "")
                self.assertFalse(engine.context(".*"))
            finally:
                os.chdir(cwd)

    def test_redacted_logs(self):
        self.assertEqual(engine.diagnose(["FAILED tests/unit/x.py::secret", "PermissionError: token"]),
                         {"signals": {"failure": 1, "permission": 1}, "targets": ["tests/unit/x.py"]})

    def test_dashboard(self):
        entry = '{"task":"test","exit":1,"tools":1,"ms":3,"bytes":0}'
        stats = engine.dashboard([entry, entry])
        self.assertEqual(stats["totals"]["test"]["successes"], 0)
        self.assertEqual(stats["totals"]["test"]["ms"], 6)
        self.assertIsNone(stats["tokens"])

    def test_failure_propagates(self):
        with patch("engine.run", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            engine.context("example")
        with self.assertRaises(ValueError):
            engine.execute(engine.argparse.Namespace(task="test", value="tests/../app/foo.py"))
