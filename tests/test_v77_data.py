import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.v77_data import PANEL, drift, drill, restore


class DataTests(unittest.TestCase):
    def test_roundtrip(self):
        report = drill()
        self.assertEqual(report["panel"], "PASS")
        self.assertEqual(report["human_review"], "NOT_EXECUTED")
        self.assertEqual(report["vps_restore"], "NOT_EXECUTED")

    def test_missing_language(self):
        lines = PANEL.read_bytes().splitlines(keepends=True)
        self.assertAlmostEqual(drift(b"".join(x for x in lines if not x.startswith(b"sus-"))), 0.2)

    def test_duplicate(self):
        data = PANEL.read_bytes()
        with self.assertRaises(ValueError):
            drift(data + b"\n" + data.splitlines()[1])

    def test_corruption_and_overwrite(self):
        data = PANEL.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidate"
            with self.assertRaises(ValueError):
                restore(data[:-1], digest, path)
            self.assertFalse(path.exists())
            path.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                restore(data, digest, path)
            self.assertEqual(path.read_bytes(), b"existing")
