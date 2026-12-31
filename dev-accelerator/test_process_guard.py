import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from process_guard import run_guarded


class GuardTests(unittest.TestCase):
    def test_exit_and_literal_arguments(self):
        code = "import sys; sys.exit(17 if sys.argv[1] == 'été & %PATH% | x' else 1)"
        with tempfile.TemporaryDirectory(prefix="été a ") as root:
            self.assertEqual(run_guarded([sys.executable, "-c", code, "été & %PATH% | x"], 10, cwd=root), 17)

    def test_invalid_input(self):
        cases = [([], 1), ("echo", 1), (["x"], 0), (["x"], float("nan")), (["x"], float("inf"))]
        for command, timeout in cases:
            with self.assertRaises(ValueError):
                run_guarded(command, timeout)

    def test_timeout_stops_descendant(self):
        grandchild = """
import time
with open('heartbeat', 'ab', buffering=0) as f:
    for _ in range(600):
        f.write(b'.')
        time.sleep(0.05)
"""
        parent = """
import subprocess, sys, time
subprocess.Popen([sys.executable, '-I', '-S', '-c', sys.argv[1]])
time.sleep(30)
"""
        # Windows lance ici trois Python à la suite : 3 s peuvent manquer sur une machine chargée.
        limit = 8 if os.name == "nt" else 3
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(subprocess.TimeoutExpired):
                run_guarded([sys.executable, "-I", "-S", "-c", parent, grandchild], limit, cwd=root)
            marker = Path(root) / "heartbeat"
            time.sleep(0.2)
            before = marker.stat().st_size
            self.assertGreater(before, 0)
            time.sleep(0.5)
            self.assertEqual(marker.stat().st_size, before)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell 5.1 required")
    def test_powershell_51(self):
        shell = shutil.which("powershell.exe")
        self.assertIsNotNone(shell)
        script = Path(__file__).with_name("smoke_s07.ps1").resolve()
        subprocess.run(  # noqa: S603
            [shell, "-NoProfile", "-NonInteractive", "-File", str(script), sys.executable],
            check=True,
            timeout=30,
        )
