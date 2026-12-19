import json
import os
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import engine


class TestEngine(unittest.TestCase):
    def test_context(self):
        self.check_context()

    def test_context_without_ripgrep(self):
        which = shutil.which
        with patch("engine.shutil.which", side_effect=lambda tool: None if tool == "rg" else which(tool)):
            self.check_context()

    def check_context(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path.cwd()
            os.chdir(temp)
            try:
                engine.run("git", "init")
                for name in ("app/a.py", "docs/secrets.md", "app/node_modules/x.ts", "app/generated.py",
                             "app/.cache/x.py", "app/untracked.py"):
                    p = Path(name)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("élément " + name, encoding="utf8")
                Path("app/a.py").write_bytes("élément\r\nélément\r\npassword = 'élément'\r\n".encode())
                engine.run("git", "add", "app", "docs", ":!app/untracked.py")
                expected = "app/a.py:1:élément\n"
                omitted = Counter()
                self.assertEqual(engine.context("élément", omitted=omitted), expected)
                self.assertEqual(omitted, {"duplicate": 1, "sensitive": 1})
                self.assertEqual(engine.context("élément", len(expected.encode()) - 1), "")
                self.assertFalse(engine.context(".*"))
            finally:
                os.chdir(cwd)

    def test_any_repository_layout(self):
        for name, visible in {"apps/api/main.py": True, "lib/keys.py": True, "deploy/secrets/x.py": False,
                              "config/credentials.yml": False, "package-lock.json": False, ".env": False,
                              ".github/workflows/ci.yml": True, "web/node_modules/a/i.js": False}.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                cwd = Path.cwd()
                os.chdir(temp)
                try:
                    Path(name).parent.mkdir(parents=True, exist_ok=True)
                    Path(name).write_text("x", encoding="utf8")
                    self.assertIs(bool(engine.eligible(name)), visible)
                finally:
                    os.chdir(cwd)

    def test_diagnosis(self):
        log = ["##[group]Run docker run x", "FAILED tests/unit/no.py", "##[endgroup]",
               "Head https://registry-1.docker.io/v2/x", "##[error]Process completed with exit code 125."]
        result = engine.diagnose("2026-12-11T20:19:19.1234567Z " + line for line in log)
        self.assertEqual((result["cause"], result["targets"], result["failed"]), ("reseau", [], True))
        result = engine.diagnose(["FAILED tests/unit/x.py::y", "password: abc", "= 1 failed ="])
        self.assertEqual((result["cause"], result["targets"]), ("test", ["tests/unit/x.py"]))
        self.assertNotIn("abc", result["excerpt"])
        self.assertFalse(engine.diagnose(["all good"])["failed"])

    def test_successful_registry_mention_does_not_hide_lint_failure(self):
        log = ["Pull completed from registry-1.docker.io/v2/",
               "In scripts/release.sh line 47:", "SC2174 (warning)",
               "##[error]Process completed with exit code 1."]
        self.assertEqual(engine.diagnose(log)["cause"], "lint")

    def test_successful_registry_mention_does_not_hide_test_failure(self):
        log = ["Image cached at registry-1.docker.io/v2/",
               "FAILED tests/unit/test_stream.py::test_cancel",
               "##[error]Process completed with exit code 1."]
        result = engine.diagnose(log)
        self.assertEqual(result["cause"], "test")
        self.assertEqual(result["targets"], ["tests/unit/test_stream.py"])

    def test_dashboard(self):
        entry = '{"task":"test","exit":1,"tools":1,"ms":3,"bytes":0}'
        stats = engine.dashboard([entry, entry])
        self.assertEqual(stats["totals"]["test"]["successes"], 0)
        self.assertEqual(stats["totals"]["test"]["ms"], 6)
        self.assertIsNone(stats["tokens"])

    def test_usage(self):
        def claude(ident, output, cwd, day="2026-12-13"):
            return {"type": "assistant", "cwd": str(cwd), "timestamp": day + "T10:00:00Z", "message": {
                "id": ident, "model": "m", "content": "texte privé",
                "usage": {"input_tokens": 1, "cache_read_input_tokens": 10, "output_tokens": output}}}

        def codex(total, cached, output):
            return {"timestamp": "2026-12-13T10:00:00Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {"total_token_usage": {
                    "input_tokens": total - output, "cached_input_tokens": cached, "output_tokens": output,
                    "total_tokens": total}}}}

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            repo, other = home / "depot", home / "depot-voisin"
            logs = {".claude/projects/p/s.jsonl": [claude("a", 2, repo), claude("a", 5, repo / "app"),
                                                   claude("b", 7, other), claude("c", 9, repo, "2026-12-01")],
                    ".claude/projects/p/reprise.jsonl": [claude("a", 5, repo)],
                    ".codex/sessions/2026/s.jsonl": [
                        {"type": "session_meta", "payload": {"cwd": str(repo)}},
                        codex(110, 40, 10), codex(110, 40, 10), codex(220, 80, 20)]}
            for name, lines in logs.items():
                path = home / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("\n".join(map(json.dumps, lines)) + '\n{"tronqu', encoding="utf8")
            data = engine.usage(home, repo, "2026-12-13")
            self.assertEqual(data["tokens"]["claude"]["m"],
                             {"calls": 1, "input": 1, "cache_write": 0, "cache_read": 10, "output": 5})
            self.assertEqual(data["tokens"]["codex"]["codex"],
                             {"calls": 2, "input": 120, "cache_write": 0, "cache_read": 80, "output": 20})
            self.assertNotIn("privé", str(data))
            self.assertEqual(engine.usage(home)["tokens"]["claude"]["m"]["calls"], 3)

    def test_failure_propagates(self):
        with patch("engine.run", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            engine.context("example")
        with self.assertRaises(ValueError):
            engine.execute(engine.argparse.Namespace(task="test", value="tests/../app/foo.py"))
