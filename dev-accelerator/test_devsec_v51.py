"""Intégration V5.1 : 80 familles, commandes, propriétaires et documents."""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import dsig
from devsec import install_lab, qualify51, quarantine
from devsec.qualify import Outcome

HERE = Path(__file__).resolve().parent


class Families(unittest.TestCase):
    def test_eighty_families_name_existing_tests(self):
        self.assertEqual(list(qualify51.FAMILIES), [f"T{i:02}" for i in range(1, 81)])
        names = set()
        for _, _, check, _ in qualify51.FAMILIES.values():
            names |= set(re.findall(r"test_devsec_\w+(?:\.\w+)+", check.command))
        loader = unittest.TestLoader()
        self.assertGreater(loader.loadTestsFromNames(sorted(names)).countTestCases(), 80)
        self.assertEqual(loader.errors, [])

    def test_full_run_covers_v48_v50_and_v51(self):
        self.assertIn("discover", qualify51.FAMILIES["T80"][2].command)

    def test_laboratory_report(self):
        mark = install_lab.fingerprint()
        with tempfile.TemporaryDirectory() as name:
            options = SimpleNamespace(labo=Path(name))
            path = Path(name) / "installation.json"
            for rows, status in ((None, "NOT_TESTED"), ([], "FAIL"), ([{"cas": "x", "ok": False}], "FAIL")):
                if rows is not None:
                    path.write_text(json.dumps({"installation": rows, "code_sha256": mark}), "utf-8")
                with self.assertRaises(Outcome) as seen:
                    qualify51._lab(options)
                self.assertEqual(seen.exception.status, status)
            good = {"installation": [{"cas": "x", "ok": True}]}
            path.write_text(json.dumps(good | {"code_sha256": mark}), "utf-8")
            self.assertIn("1 mesures", qualify51._lab(options))
            path.write_text(json.dumps(good), "utf-8")  # rapport d'une autre version du code
            with self.assertRaises(Outcome) as seen:
                qualify51._lab(options)
            self.assertEqual(seen.exception.status, "NOT_TESTED")

    def test_a_skipped_test_is_never_a_pass(self):
        for text, good in (("9 tests, 0 échecs, 0 ignorés", True), ("9 tests, 0 échecs, 10 ignorés", False)):
            with mock.patch.object(qualify51, "_suite", return_value=lambda _, text=text: text):
                if good:
                    self.assertEqual(qualify51._everything(None), text)
                else:
                    with self.assertRaises(Outcome) as seen:
                        qualify51._everything(None)
                    self.assertEqual(seen.exception.status, "SKIP")

    def test_missing_powershell_is_never_a_pass(self):
        with mock.patch.object(qualify51.shutil, "which", return_value=None):
            with self.assertRaises(Outcome) as seen:
                qualify51._shell(None)
        self.assertEqual(seen.exception.status, "NOT_TESTED")
        with mock.patch.object(qualify51.shutil, "which", return_value="pwsh"):
            with mock.patch.object(qualify51, "_suite", return_value=lambda _: "ok"):
                self.assertEqual(qualify51._shell(None), "ok")

    def test_launcher(self):
        for system, word in (("nt", "powershell.exe"), ("posix", "sh")):
            with mock.patch.object(qualify51.os, "name", system):
                command = qualify51._launcher()
            self.assertEqual(command[0], word)


class Commands(unittest.TestCase):
    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return dsig.main(list(args)), out.getvalue()

    def test_every_new_command_answers(self):
        root = ["--root", str(HERE)]
        for args in (
            ["quarantine", "list"],
            ["quarantine", "verify"],
            ["dependencies", "verify", *root],
            ["dependencies", "exposure", *root],
            ["python", "imports", "surface", *root],
            ["python", "inventory", *root],
            ["mcp", "identity", "verify", *root],
            ["mcp", "exposure", "--projet", *root],
            ["incidents", "exercise"],
        ):
            with self.subTest(args[0]):
                self.assertEqual(self.run_it(*args)[0], 0, args)

    def test_previous_commands_are_unchanged(self):
        for key in (("mcp", "verify"), ("python", "doctor"), ("qualify",), ("updates",), ("finance",)):
            self.assertIn(key, dsig.COMMANDS)
        with mock.patch.object(dsig.qualify50.qualify, "main", return_value=0) as main:
            self.assertEqual(self.run_it("qualify")[0], 0)
            self.assertEqual(len(main.call_args[0][1]), 60)
            self.assertEqual(self.run_it("qualify", "v51")[0], 0)
            self.assertEqual(len(main.call_args[0][1]), 80)


class Integration(unittest.TestCase):
    def test_every_v51_file_has_one_owner(self):
        lanes = json.loads((HERE / "owners.json").read_text("utf-8"))
        owned = [x for lane in lanes.values() for x in lane["files"]]
        self.assertEqual(len(owned), len(set(owned)))
        for path in (HERE / "v51").iterdir():
            self.assertIn(f"dev-accelerator/v51/{path.name}", owned)
        for name in owned:
            if "/v51/" in name or "v51" in name:
                self.assertTrue((HERE.parent / name).is_file(), name)

    def test_consumers_share_one_decision_registry(self):
        """Aucun module ne porte sa propre liste de paquets refusés."""
        for item in quarantine.current()["entrees"]:
            for path in (HERE / "devsec").glob("*.py"):
                self.assertNotIn(item["nom"], path.read_text("utf-8"), path.name)

    def test_documents_have_valid_links(self):
        for path in (HERE / "v51").glob("*.md"):
            for target in re.findall(r"\]\(([^)#]+)[^)]*\)", path.read_text("utf-8")):
                if not target.startswith("http"):
                    self.assertTrue((path.parent / target).exists(), f"{path.name} : {target}")


if __name__ == "__main__":
    unittest.main()
