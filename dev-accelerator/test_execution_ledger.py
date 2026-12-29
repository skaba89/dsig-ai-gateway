import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from execution_ledger import Completed, Conflict, Unresolved, execute_once


class LedgerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "état agent.db"
        self.args = (self.db, "tenant/user", "private-key-example", "publish", {"b": 2, "a": 1})

    def test_scoped_replay(self):
        self.assertEqual(execute_once(*self.args, lambda: 42), 42)
        with self.assertRaises(Completed):
            execute_once(*self.args[:-1], {"a": 1, "b": 2}, self.fail)
        with self.assertRaises(Conflict):
            execute_once(*self.args[:-1], {}, self.fail)
        with self.assertRaises(Conflict):
            execute_once(*self.args[:3], "delete", self.args[-1], self.fail)
        execute_once(self.db, "other", *self.args[2:], lambda: None)
        self.assertNotIn(b"private-key-example", self.db.read_bytes())

    def test_race(self):
        effects = []

        def attempt(i):
            try:
                execute_once(*self.args, lambda: effects.append(i))
            except (Unresolved, Completed):
                pass

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(attempt, range(24)))
        self.assertEqual(len(effects), 1)

    def test_process_interruption(self):
        code = """import os, sys
from execution_ledger import execute_once
execute_once(sys.argv[1], 'owner', 'id', 'write', {}, lambda: os._exit(17))
"""
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-B", "-c", code, os.fspath(self.db)],
            cwd=Path(__file__).parent, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 17)
        with self.assertRaises(Unresolved):
            execute_once(self.db, "owner", "id", "write", {}, self.fail)

    def test_failure_and_invalid_key(self):
        with self.assertRaises(ValueError):
            execute_once(self.db, "owner", " ", "write", {}, self.fail)
        with self.assertRaises(ZeroDivisionError):
            execute_once(*self.args, lambda: 1 / 0)
        with self.assertRaises(Unresolved):
            execute_once(*self.args, self.fail)
