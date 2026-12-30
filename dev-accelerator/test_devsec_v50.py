"""Intégration V5.0 : commandes, 60 familles et propriété des fichiers."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dsig
from devsec import qualify, qualify50

HERE = Path(__file__).resolve().parent


class Integration(unittest.TestCase):
    def run_dsig(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            return dsig.main([str(x) for x in args]), out.getvalue()

    def test_sixty_families_name_real_tests(self):
        self.assertEqual(list(qualify50.FAMILIES), [f"T{i:02}" for i in range(1, 61)])
        loader = unittest.TestLoader()
        for name, (_, _, check, _) in qualify50.FAMILIES.items():
            if name not in ("T50", "T60") and check.command.startswith("python -m unittest test"):
                loader.loadTestsFromNames(check.command.split()[3:])
        self.assertEqual(loader.errors, [])

    def test_a_family_runs_and_writes_masked_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "preuve.json"
            self.assertEqual(self.run_dsig("qualify", "--seulement", "T51-T53,T59", "--sortie", target)[0], 0)
            rows = json.loads(target.read_text("utf-8"))["tests"]
        self.assertEqual([x["id"] for x in rows], ["T51", "T52", "T53", "T59"])
        self.assertEqual({x["statut"] for x in rows[:3]}, {"PASS"})
        with self.assertRaises(ValueError):
            qualify._range("T61", qualify50.FAMILIES)

    def test_launcher_matches_the_system(self):
        for name, part in (("nt", "powershell.exe"), ("posix", "sh")):
            with mock.patch.object(qualify50.os, "name", name):
                self.assertEqual(qualify50._launcher()[0], part)

    def test_commands(self):
        for args in (
            ("keys", "verify"),
            ("updates", "inventory", "--root", HERE / "v50"),
            ("skills", "review"),
            ("agents", "memory", "inventory"),
            ("finance", "test"),
        ):
            with self.subTest(args):
                self.assertEqual(self.run_dsig(*args)[0], 0)
        self.assertEqual(self.run_dsig("skills", "qualify")[0], 1)
        self.assertEqual(self.run_dsig("agents", "sessions", "report", HERE / "absent")[0], 2)

    def test_doctor_covers_the_new_registries(self):
        with mock.patch.object(dsig.pycompat, "doctor", return_value={"constats": []}):
            rows = {x["controle"]: x["statut"] for x in dsig.audit(HERE.parent)}
        self.assertEqual((rows["clés de signature"], rows["inventaire des mises à jour"]), ("PASS", "PASS"))

    def test_every_v50_file_has_one_owner(self):
        plan = json.loads((HERE / "owners.json").read_text("utf-8"))
        owned = {x for lane in plan.values() for x in lane["files"]}
        files = [
            *(HERE / "v50").rglob("*"),
            *(HERE / "finance").glob("*.py"),
            *(HERE / "devsec").glob("*.py"),
        ]
        missing = {x.relative_to(HERE.parent).as_posix() for x in files if x.is_file()} - owned
        self.assertEqual(missing, set())


if __name__ == "__main__":
    unittest.main()
