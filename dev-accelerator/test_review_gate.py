"""Régressions S06 sur un dépôt local isolé."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lanes import git

CLI = Path(__file__).resolve().with_name("review_gate.py")


class ReviewGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        git("init", "-q", "-b", "base")
        git("config", "user.name", "review")
        git("config", "user.email", "review@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("commit", "--allow-empty", "-qm", "base")
        git("checkout", "-qb", "candidate")

    def check_cli(self, files, expected, base="base"):
        for name, body in files.items():
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "candidate")
        for name in files:
            Path(name).unlink()
        result = subprocess.run(  # noqa: S603 - CLI locale, arguments de test fixes
            [sys.executable, "-B", str(CLI), "--base=" + base],
            capture_output=True, check=False, timeout=20,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "NO-GO" if expected else "GO")
        return report

    def test_committed_code_never_executed(self):
        report = self.check_cli({"été test.py": "raise SystemExit(4)\n"}, 0)
        self.assertEqual(report["sha"], git("rev-parse", "HEAD"))

    def test_indentation(self):
        report = self.check_cli({"bad.py": "    x = 1\n"}, 1)
        self.assertEqual(report["bloquant"][0]["ou"], "bad.py:1")

    def test_manual_review(self):
        report = self.check_cli({
            "requirements.txt": "example\n",
            ".mcp.json": "{}\n",
            ".github/workflows/test.yml": "permissions: write-all\n",
        }, 1)
        self.assertEqual(len(report["a_justifier"]), 3)
        self.assertFalse(report["bloquant"])

    def test_secret(self):
        fake = "ghp_" + "Z" * 36
        report = self.check_cli({"sample.txt": fake}, 1)
        self.assertTrue(report["bloquant"])
        self.assertNotIn(fake, json.dumps(report))

    def test_invalid_ref(self):
        self.check_cli({"sample.txt": "ok"}, 2, "missing")

    def test_option_is_not_a_revision(self):
        self.check_cli({"sample.txt": "ok"}, 2, "--help")
