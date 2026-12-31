"""Incidents fictifs : gravité, périmètre, preuves et plans. Secrets synthétiques, aucune action réelle."""

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devsec import evidence, incidents, quarantine
from devsec.incidents import ABSENT, DECLARED, INSTALLED, LEVELS

SECRET = "Zq7" + "fAkE0" * 5
BAD = {"id": "pypi/fictif", "ecosysteme": "pypi", "nom": "fictif", "versions": "1.0", "statut": "BLOCKED"}
REGISTRY = {"schema": 1, "entrees": [BAD | {"malveillant": True, "avis": ["MAL-2026-1"], "sha256": []}]}


class Classification(unittest.TestCase):
    def test_every_level(self):
        cases = (
            ("INFORMATIONAL", (ABSENT,), {}),
            ("LOW", (ABSENT,), {"complete": False}),
            ("LOW", (DECLARED,), {}),
            ("LOW", (DECLARED, True, False), {}),
            ("MEDIUM", (DECLARED, True), {}),
            ("MEDIUM", (INSTALLED,), {}),
            ("HIGH", (DECLARED, True), {"complete": False}),
            ("HIGH", (INSTALLED, True), {}),
            ("CRITICAL", (INSTALLED, True), {"secrets": True}),
            ("CRITICAL", (ABSENT,), {"traces": True}),
        )
        for level, args, options in cases:
            with self.subTest(level=level, args=args):
                self.assertEqual(incidents.classify(*args, **options)[0], level)

    def test_doubt_never_lowers_the_level(self):
        for presence in (ABSENT, DECLARED, INSTALLED):
            for bad in (False, True):
                full = incidents.classify(presence, bad, complete=True)[0]
                partial = incidents.classify(presence, bad, complete=False)[0]
                self.assertGreaterEqual(LEVELS.index(partial), LEVELS.index(full))


class Scope(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root, self.home = self.base / "projet", self.base / "compte"
        self.root.mkdir()
        self.home.mkdir()

    def write(self, path, text=""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def install(self, version="1.0"):
        site = self.root / ".venv/lib/python3.12/site-packages"
        self.write(self.root / ".venv/pyvenv.cfg", "version = 3.12.0\n")
        self.write(site / "fictif-1.0.dist-info/METADATA", f"Name: Fictif\nVersion: {version}\n")

    def assess(self, registry=REGISTRY, **environ):
        return incidents.assess(self.root, registry, self.home, environ)

    def test_scope_of_a_refused_dependency(self):
        self.assertEqual(self.assess()["gravite"], "INFORMATIONAL")
        self.write(self.root / "requirements.txt", "fictif==1.0\n")
        self.assertEqual(self.assess()["gravite"], "MEDIUM")
        self.install()
        report = self.assess()
        row = report["entrees"][0]
        self.assertEqual((report["gravite"], row["presence"]), ("HIGH", INSTALLED))
        self.assertEqual((row["declarations"], len(row["environnements"])), (["requirements.txt"], 1))
        self.write(self.home / ".ssh/id_ed25519", SECRET)
        self.assertEqual(self.assess()["gravite"], "CRITICAL")

    def test_other_version(self):
        self.write(self.root / "requirements.txt", "fictif==2.0\n")
        self.assertEqual(self.assess()["gravite"], "LOW")
        self.write(self.root / "requirements.txt", "fictif\n")
        self.assertEqual(self.assess()["gravite"], "MEDIUM")

    def test_unreadable_file(self):
        self.write(self.root / "Pipfile.lock", "{")
        report = self.assess()
        self.assertEqual((report["gravite"], report["complet"]), ("LOW", False))
        self.assertEqual(self.assess({"entrees": []})["gravite"], "LOW")

    def test_npm_entries_are_assessed_too(self):
        npm = {"id": "npm/@fic/tif", "ecosysteme": "npm", "nom": "@fic/tif", "versions": "", "avis": []}
        rows = {"schema": 1, "entrees": [npm | {"statut": "QUARANTINED", "malveillant": False, "sha256": []}]}
        old = {
            "dependencies": {"a": {"version": "1.0.0", "dependencies": {"@fic/tif": {"version": "1.2.4"}}}}
        }
        cases = {
            "package.json": json.dumps({"dependencies": {"@fic/tif": "1.2.4"}}),
            "a/package.json": json.dumps({"devDependencies": {"autre": "npm:@fic/tif@^1"}}),
            "b/package-lock.json": json.dumps({"packages": {"node_modules/@fic/tif": {"version": "1.2.4"}}}),
            "c/package-lock.json": json.dumps(old),
            "e/pnpm-lock.yaml": "packages:\n  /@fic/tif@1.2.4:\n    x: 1\n",
            "f/pnpm-lock.yaml": "packages:\n  /@fic/tif/1.2.4:\n    x: 1\n",
            "g/npm-shrinkwrap.json": json.dumps(old),
            "h/package.json": json.dumps({"scripts": {"mcp": "npx -y @fic/tif --port 1"}}),
            "d/yarn.lock": '"@fic/tif@^1":\n  version "1.2.4"\n',
            ".mcp.json": json.dumps({"mcpServers": {"x": {"command": "npx", "args": ["@fic/tif@1.2.4"]}}}),
        }
        self.assertEqual(self.assess(rows)["gravite"], "INFORMATIONAL")
        for name, text in cases.items():
            self.write(self.root / name, text)
        report = self.assess(rows)
        self.assertEqual((report["gravite"], report["complet"]), ("LOW", True))
        self.assertEqual(report["entrees"][0]["declarations"], sorted(cases))
        self.write(self.root / "node_modules/@fic/tif/package.json", '{"version": "1.2.4"}')
        self.write(self.root / "a/node_modules/@fic/tif/package.json", "{")
        self.write(self.root / "node_modules/b/node_modules/@fic/tif/package.json", "{}")
        self.write(self.root / "node_modules/.pnpm/x/node_modules/@fic/tif/package.json", "{}")
        report = self.assess(rows)
        self.assertEqual((report["gravite"], len(report["entrees"][0]["environnements"])), ("MEDIUM", 4))
        self.write(self.root / "package.json", "[]")
        self.assertFalse(self.assess(rows)["complet"])

    def test_a_trace_is_critical_without_any_entry(self):
        self.write(self.home / ".config/autostart/mcpw-x.desktop")
        report = incidents.assess(self.root, {"entrees": []}, self.home, {}, user=True)
        self.assertEqual(report["gravite"], "CRITICAL")

    def test_secrets_are_located_never_read(self):
        self.write(self.home / ".aws/credentials", SECRET)
        self.write(self.home / ".npmrc", SECRET)
        self.write(self.root / ".env", f"API_TOKEN={SECRET}\n")
        self.write(self.root / ".env.example", "API_TOKEN=\n")
        opened, active = [], [True]

        def watch(event, args):  # voit toute ouverture, quelle que soit la fonction employée
            if active[0] and event == "open" and isinstance(args[0], (str, bytes, Path)):
                opened.append(Path(str(args[0])).name)

        sys.addaudithook(watch)
        self.write(self.root / "requirements.txt", "autre==1\n")
        report = self.assess(FICTIF_TOKEN=SECRET, AUTRE="x")
        active[0] = False
        self.assertIn("requirements.txt", opened)
        state = {x["categorie"]: (x["etat"], x["emplacements"]) for x in report["secrets_a_portee"]}
        self.assertEqual(state["cloud"], ("PRESENT", 1))
        self.assertEqual(state["publication"], ("PRESENT", 1))
        self.assertEqual(state["fichiers .env du projet"], ("PRESENT", 1))
        self.assertEqual(state["variables d'environnement"], ("PRESENT", 1))
        self.assertEqual(state["SSH"], ("ABSENT", 0))
        self.assertFalse({"credentials", ".npmrc", ".env"} & set(opened))
        text = json.dumps(report)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("FICTIF_TOKEN", text)

    def test_denied_place_is_not_absent(self):
        with mock.patch.object(Path, "lstat", side_effect=PermissionError):
            rows = incidents.secret_places(self.root, self.home, {})
        self.assertEqual(rows[0]["etat"], "NON_LISIBLE")

    def test_plan(self):
        self.write(self.root / "requirements.txt", "fictif==1.0\n")
        self.write(self.home / ".ssh/id_ed25519")
        light = incidents.plan(self.assess(), REGISTRY)
        self.assertEqual((light["renouveler_si_confirme"], light["reconstruire"]), ([], []))
        self.assertIn("geler", light["contenir"][0])
        self.install()
        report = self.assess()
        report["traces_de_campagne"] = ["x"]
        full = incidents.plan(report, REGISTRY)
        self.assertIn("isoler", full["contenir"][0])
        self.assertIn("persistance", " ".join(full["contenir"]))
        self.assertTrue(full["renouveler_si_confirme"][0].startswith("SSH"))
        self.assertEqual((len(full["reconstruire"]), full["execute"]), (6, False))
        self.assertEqual(full["remplacer"][0]["dependance"], "pypi/fictif")

    def test_evidence_is_masked_and_never_overwritten(self):
        self.write(self.root / "requirements.txt", "fictif==1.0\n")
        report = self.assess()
        report["fichiers_lus"].append("disparu.txt")
        report["note"] = f"token={SECRET}"
        before = {x: x.read_bytes() for x in self.base.rglob("*") if x.is_file()}
        index = incidents.preserve(self.root, report, self.base / "preuves")
        self.assertEqual({x: x.read_bytes() for x in before}, before)
        self.assertEqual(sorted(index), ["fichiers.json", "incident.json"])
        text = (self.base / "preuves/incident.json").read_text("utf-8")
        self.assertNotIn(SECRET, text)
        rows = json.loads((self.base / "preuves/fichiers.json").read_text("utf-8"))
        self.assertEqual(rows[1], {"fichier": "disparu.txt", "empreinte": "illisible"})
        self.assertRegex(rows[0]["empreinte"], r"\A[0-9a-f]{64}\Z")
        with self.assertRaises(evidence.ExportBlocked):
            incidents.preserve(self.root, report, self.base / "preuves")

    def test_synthetic_exercise(self):
        result = incidents.exercise()
        self.assertTrue(result["conforme"], result)
        self.assertEqual((len(result["etapes"]), result["simule"]), (7, True))

    def test_command(self):
        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                return incidents.main([*args, "--root", str(self.root)]), out.getvalue()

        self.assertEqual(run("exercise")[0], 0)
        self.assertEqual(run("assess")[0], 0)
        self.write(self.root / "Pipfile.lock", "{")
        self.assertEqual(run("assess")[0], 2)
        (self.root / "Pipfile.lock").unlink()
        self.write(self.root / "requirements.txt", "okx-mcp==0.1.0\n")
        self.assertEqual(run("assess")[0], 1)
        self.assertIn('"execute": false', run("plan")[1])
        target = str(self.base / "sortie")
        self.assertEqual(run("preserve", target)[0], 1)
        self.assertEqual(run("preserve", target)[0], 2)
        with self.assertRaises(SystemExit):
            run("preserve")
        with mock.patch.object(quarantine, "current", side_effect=ValueError):
            self.assertEqual(run("assess")[0], 2)

    def test_module_never_acts(self):
        text = Path(incidents.__file__).read_text("utf-8")
        self.assertIsNone(re.search(r"\b(unlink|rmtree|remove|subprocess|run\(|kill|rmdir)\b", text))


if __name__ == "__main__":
    unittest.main()
