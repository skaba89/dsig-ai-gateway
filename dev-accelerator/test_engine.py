import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from argparse import Namespace
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import engine


class TestEngine(unittest.TestCase):
    def test_compact_logs(self):
        for log, code in (("private", 0), ("private\nFound 2 errors.", 1)):
            with patch("sys.stdin", io.StringIO(log)):
                status, output = engine.execute(Namespace(task="logs", compact=True))
            self.assertEqual(status, code)
            self.assertEqual(json.loads(output), dict(failed=bool(code), target_count=0,
                                                      cause="lint" if code else "autre"))

    def test_compact_ci(self):
        args = Namespace(task="ci", compact=True, value="42", repo="org/repo")
        with patch("engine.ci_logs", return_value=[("private", []), ("name", ["Found 1 error."])]):
            status, output = engine.execute(args)
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(output), [dict(failed=True, cause=c, target_count=0)
                                              for c in ("autre", "lint")])
        with patch("engine.ci_logs", return_value=[]), self.assertRaises(RuntimeError):
            engine.execute(args)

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


class HistoryTests(unittest.TestCase):
    def test_runs_and_omissions(self):
        item = json.dumps(dict(task="context", exit=0, omitted={"duplicate": 2}, query="confidentiel"))
        code, output = engine.history([item, item, '{"task":"test","exit":3}', item], 500)
        self.assertEqual(code, 1)
        self.assertNotIn("confidentiel", output)
        self.assertEqual(json.loads(output), {
            "tasks": {"context": 3, "test": 1}, "nonzero": {"test": 1},
            "omitted": {"duplicate": 6}, "older": 0,
            "recent": [["context", 0, 2], ["test", 3, 1], ["context", 0, 1]],
        })

    def test_bounded_suffix_keeps_failure_totals(self):
        rows = [json.dumps({"task": "ci", "exit": i % 2}) for i in range(1000)]
        for budget in (110, 150, 500):
            status, data = engine.history(iter(rows), budget)
            self.assertLessEqual(len(data.encode()), budget)
            self.assertEqual(status, 1)
            summary = json.loads(data)
            self.assertEqual(summary["nonzero"], {"ci": 500})
            self.assertGreater(summary["older"], 0)
            self.assertEqual(summary["recent"], [["ci", i % 2, 1] for i in range(summary["older"], 1000)])

    def test_invalid_input(self):
        for line in ("invalid", "[]", '{"task":"private","exit":0}', '{"task":"ci","exit":true}',
                     '{"task":"test","exit":0,"omitted":{"unknown":1}}'):
            with self.assertRaises(ValueError):
                engine.history([line], 1000)
        for budget in (0, 10, 65537):
            with self.assertRaises(ValueError):
                engine.history([], budget)
        self.assertEqual(engine.history([], 100)[0], 0)

    def test_history_cli(self):
        for data, expected in [('{"task":"context","exit":1}', 1), ('{"task":"logs","exit":0}', 0),
                               ('{"task":"test","exit":0}\ninvalid', 2)]:
            with (
                patch.object(sys, "argv", ["engine.py", "history", "--budget", "160"]),
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()))),
                patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())) as output,
                patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO())) as errors,
            ):
                self.assertEqual(engine.main(), expected)
                result = output.buffer.getvalue()
                if expected == 2:
                    self.assertEqual(result, b"")
                else:
                    errors.flush()
                    self.assertEqual(errors.buffer.getvalue(), b"")
                    self.assertLessEqual(len(result), 160)
                    self.assertEqual(json.loads(result)["older"], 0)


class SymbolTests(unittest.TestCase):
    def test_ast_with_ripgrep_or_git(self):
        self.exercise_search()

    def test_git_fallback(self):
        which = shutil.which
        with patch("engine.shutil.which", side_effect=lambda tool: None if tool == "rg" else which(tool)):
            self.exercise_search()

    def exercise_search(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path.cwd()
            os.chdir(temp)
            try:
                engine.run("git", "init")
                source = (
                    "raise RuntimeError('never import')\n"
                    "class First:\n"
                    "    async def lookup(self, value='private text'): pass\n"
                    "class Second:\n"
                    "    def lookup(self): pass\n"
                    "# def lookup(): pass\n"
                    "other = 'def lookup()'\n"
                )
                for name in ("app.py", "untracked.py", "secrets.py", "generated.py"):
                    Path(name).write_text(source, encoding="utf-8")
                Path("invalid.py").write_text("def lookup(:", encoding="utf-8")
                engine.run("git", "add", "app.py", "secrets.py", "generated.py", "invalid.py")
                expected = "app.py:3:First.lookup\n"
                self.assertEqual(engine.symbol("First.lookup"), expected)
                self.assertEqual(engine.symbol("lookup"), expected + "app.py:5:Second.lookup\n")
                omitted = Counter()
                self.assertEqual(engine.symbol("lookup", len(expected.encode()), omitted), expected)
                self.assertEqual(omitted, {"budget": 1, "unparsed": 1})
                self.assertEqual(engine.symbol("other"), "")
            finally:
                os.chdir(cwd)

    def test_invalid_queries(self):
        for query in ("", "a..b", "a.*", "../values", "a\nb", "--help"):
            with self.assertRaises(ValueError):
                engine.symbol(query)

    def test_history(self):
        status, result = engine.history(['{"task":"symbol","exit":1,"omitted":{"unparsed":2}}'], 256)
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(result)["omitted"], {"unparsed": 2})
