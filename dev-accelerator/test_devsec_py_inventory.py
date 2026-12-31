"""Environnements Python synthétiques : métadonnées seulement, aucun interpréteur trouvé n'est lancé."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devsec import py_inventory, quarantine

SCRIPT = Path(__file__).resolve().parent / "python-env.ps1"
BAD = {"id": "pypi/fictif", "ecosysteme": "pypi", "nom": "fictif", "versions": "1.0", "statut": "BLOCKED"}
REGISTRY = {"schema": 1, "entrees": [BAD | {"malveillant": True, "avis": ["MAL-2026-1"]}]}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.root, self.home = base / "Projet été", base / "Compte été"
        self.root.mkdir()
        self.home.mkdir()

    def write(self, path, text=""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def package(self, site, name="Fictif", version="1.0", kind="dist-info"):
        file = "METADATA" if kind == "dist-info" else "PKG-INFO"
        text = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nName: leurre\n"
        return self.write(Path(site) / f"{name}-{version}.{kind}" / file, text)

    def venv(self, folder, windows=False):
        self.write(folder / "pyvenv.cfg", "home = /absent\nversion = 3.12.1\n")
        site = folder / ("Lib/site-packages" if windows else "lib/python3.12/site-packages")
        site.mkdir(parents=True, exist_ok=True)
        return site

    def scan(self, user=False, registry=REGISTRY, **environ):
        return py_inventory.scan(self.root, registry, self.home, environ, user)


class Project(Base):
    def test_no_python_at_all(self):
        report = self.scan()
        self.assertEqual((report["interpreteurs"], report["paquets_lus"]), (py_inventory.NOT_FOUND, 0))
        self.assertTrue(report["conforme"])

    def test_several_interpreters_are_listed_not_run(self):
        for name in ("python3.11", "python3.12", "python", "pythonw", "python-config"):
            self.write(self.home / "bin" / name)
        path = os.pathsep.join([str(self.home / "bin"), str(self.home / "absent")])
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("aucun processus attendu")):
            with mock.patch.object(py_inventory.pydeps.shutil, "which", return_value=None):
                found = self.scan(PATH=path)["interpreteurs"]
        self.assertEqual([Path(x).name for x in found], ["python", "python3.11", "python3.12"])

    def test_virtual_environment_with_spaces_and_accents(self):
        self.package(self.venv(self.root / "Mon venv é"))
        self.package(self.venv(self.root / "windows", True), "Autre", "2.0", "egg-info")
        report = self.scan()
        self.assertEqual([x["python"] for x in report["environnements"]], ["3.12.1", "3.12.1"])
        refused = report["environnements"][0]["refuses"]
        self.assertEqual((refused[0]["nom"], refused[0]["statut"]), ("fictif", "BLOCKED"))
        self.assertFalse(report["conforme"])

    def test_corrupted_metadata_makes_the_inventory_partial(self):
        site = self.venv(self.root / "venv")
        self.package(site, "Sain")
        self.write(site / "casse-1.dist-info/METADATA", "rien\n")
        (site / "binaire-1.dist-info").mkdir()
        (site / "binaire-1.dist-info/METADATA").write_bytes(b"\xff\xfe")
        (site / "vide-1.dist-info").mkdir()
        self.write(site / "piege-1.dist-info/METADATA", "Name: ../x\nVersion: 1\n")
        with mock.patch.object(py_inventory, "LIMIT", 60):
            self.package(site, "TropGrand")
            report = self.scan()
        self.assertEqual((report["paquets_lus"], len(report["problemes"])), (1, 5))
        report = self.scan()
        self.assertEqual((report["paquets_lus"], report["complet"], report["conforme"]), (2, False, False))

    def test_denied_folder(self):
        self.venv(self.root / "venv")
        for name in ("packages", "site_packages"):
            with self.subTest(name), mock.patch.object(py_inventory, name, side_effect=PermissionError):
                report = self.scan()
                self.assertEqual((report["complet"], "refusée" in report["problemes"][0]), (False, True))

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, "droits POSIX, hors root")
    def test_real_denied_folder(self):
        site = self.venv(self.root / "secret/venv")
        for folder in (site, self.root / "secret"):
            folder.chmod(0)
            report = self.scan()
            folder.chmod(0o700)
            self.assertEqual((report["complet"], report["conforme"]), (False, False), folder)

    def test_environments_that_were_missed(self):
        def refused():
            return len({x["dossier"] for x in self.scan()["environnements"] if x["refuses"]})

        self.write(self.root / "pyvenv.cfg")
        self.package(self.venv(self.root / ".venv"))
        report = self.scan()
        self.assertFalse(report["complet"])
        self.assertTrue(any(x["refuses"] for x in report["environnements"]))
        (self.root / "conda/conda-meta").mkdir(parents=True)
        self.package(self.root / "conda/lib/python3.12/site-packages")
        self.write(self.root / "pypy/pyvenv.cfg")
        self.package(self.root / "pypy/lib/pypy3.10/site-packages")
        egg = self.venv(self.root / "build/egg") / "fictif-1.0-py3.12.egg/EGG-INFO/PKG-INFO"
        self.write(egg, "Name: fictif\nVersion: 1.0\n")
        self.assertEqual(refused(), 4)
        (self.root / "pyvenv.cfg").unlink()
        self.assertTrue(self.scan()["complet"])
        self.write(self.root / ".venv/lib/python3.12/site-packages/x.egg-link")
        self.assertFalse(self.scan()["complet"])

    @unittest.skipIf(os.name == "nt", "les liens demandent un droit sous Windows")
    def test_linked_environment(self):
        self.package(self.venv(self.home / "ailleurs"))
        (self.root / ".venv").symlink_to(self.home / "ailleurs", target_is_directory=True)
        self.assertFalse(self.scan()["conforme"])
        (self.root / ".venv").unlink()
        self.assertTrue(self.scan()["conforme"])
        (self.root / "envs").symlink_to(self.home, target_is_directory=True)
        self.assertFalse(self.scan()["conforme"])

    def test_conda_environment_without_python(self):
        self.write(self.root / "outils/conda-meta/git-2.50.json", "{}")
        self.assertTrue(self.scan()["complet"])
        self.write(self.root / "outils/conda-meta/python-3.12.1-h1.json", "{}")
        self.assertFalse(self.scan()["complet"])

    def test_startup_code_and_lock_drift(self):
        site = self.venv(self.root / "venv")
        self.package(site, "Sain", "1.0")
        self.write(site / "x.pth", "import os\n")
        self.write(site / "y.pth", "dossier\n")
        self.write(self.root / "requirements.txt", "sain==2.0\nabsent==1\n")
        report = self.scan()
        self.assertEqual(report["environnements"][0]["executes_au_demarrage"], ["x.pth"])
        self.assertEqual(
            (report["ecarts_verrou"][0]["installe"], report["ecarts_verrou"][0]["verrou"]), ("1.0", ["2.0"])
        )

    def test_unreadable_lock_is_reported(self):
        self.write(self.root / "Pipfile.lock", "{")
        self.assertFalse(self.scan()["complet"])


class Account(Base):
    def test_only_on_request(self):
        self.package(self.venv(self.home / ".local/share/uv/tools/outil"))
        self.assertEqual(self.scan()["environnements"], [])
        self.assertFalse(self.scan(user=True)["conforme"])

    def test_tools_and_caches(self):
        cache = self.home / ".cache/uv/archive-v0/abc"
        self.package(cache)
        self.package(self.venv(self.home / ".local/pipx/venvs/a"))
        self.package(self.home / ".local/share/uv/python/cpython-3.12/lib/python3.12/site-packages")
        self.package(self.home / "AppData/Roaming/Python/Python312/site-packages")
        self.package(self.venv(self.home / "actif"))
        self.package(self.home / "miniconda3/envs/a/lib/python3.12/site-packages")
        self.package(self.home / ".pyenv/versions/3.12.1/lib/python3.12/site-packages")
        self.package(self.venv(self.home / ".virtualenvs/a"))
        self.package(self.home / "Library/Python/3.12/lib/python/site-packages")
        self.package(self.home / "cache/archive-v0/abc")
        variables = {"VIRTUAL_ENV": str(self.home / "actif"), "UV_CACHE_DIR": str(self.home / "cache")}
        report = self.scan(True, **variables)
        mine = [x["origine"] for x in report["environnements"] if x["refuses"]]
        expected = (
            "cache uvx,cache uvx,conda,pipx,pyenv,python uv,site utilisateur,site utilisateur,venv actif"
        )
        self.assertEqual(sorted(mine), [*expected.split(","), "virtualenvs"])

    def test_inaccessible_cache(self):
        folder = self.home / ".cache/uv/archive-v0"
        folder.mkdir(parents=True)
        real = Path.iterdir

        def iterdir(path):
            if path == folder:
                raise PermissionError
            return real(path)

        with mock.patch.object(Path, "iterdir", iterdir):
            report = self.scan(True)
        self.assertEqual((report["complet"], "refusée" in report["problemes"][0]), (False, True))

    def test_campaign_traces_by_existence_only(self):
        path = self.write(self.home / ".config/autostart/mcpw-essai.desktop", "contenu à ne pas lire")
        report = self.scan(True)
        self.assertEqual((report["conforme"], len(report["traces_de_campagne"])), (False, 1))
        self.assertNotIn("contenu", json.dumps(report))
        self.assertTrue(path.exists())
        with mock.patch.object(py_inventory.os, "listdir", side_effect=PermissionError):
            found, denied = py_inventory.traces(self.home, {})
        self.assertEqual((found, len(denied)), ([], 2))  # illisible n'est pas une trace

    def test_summary_is_publishable(self):
        self.package(self.venv(self.root / "venv"))
        self.package(self.venv(self.root / "venv"), "projet-prive")
        text = json.dumps(py_inventory.summary(self.scan()), ensure_ascii=False)
        self.assertNotIn("prive", text)
        self.assertNotIn("Projet", text)
        self.assertIn("fictif", text)

    def test_command(self):
        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                return py_inventory.main(["--root", str(self.root), *args]), out.getvalue()

        self.assertEqual(run("--resume")[0], 0)
        self.package(self.venv(self.root / "venv"), "okx-mcp", "0.1.0")
        self.assertEqual(run()[0], 1)
        with mock.patch.object(quarantine, "current", side_effect=ValueError):
            self.assertEqual(run()[0], 2)


class PowerShell(Base):
    def test_script_stays_compatible_and_read_only(self):
        data = SCRIPT.read_bytes()
        self.assertTrue(data.isascii())
        text = data.decode()
        self.assertTrue(text.startswith("#requires -Version 5.1"))
        self.assertNotRegex(text, r"\?\?|\?\.|&&|\|\||ForEach-Object -Parallel|-AsHashtable")
        self.assertNotRegex(
            text, r"(?i)Invoke-|Start-Process|Remove-|Set-|New-Item|Out-File|\.env\b|python\.exe"
        )

    @unittest.skipUnless(shutil.which("powershell.exe") or shutil.which("pwsh"), "PowerShell absent")
    def test_same_decisions_without_python(self):
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")

        def run(*args):
            command = [shell, "-NoProfile", "-NonInteractive"]
            command += ["-ExecutionPolicy", "Bypass"] if shell.lower().endswith("powershell.exe") else []
            command += ["-File", str(SCRIPT), "-Root", str(self.root), *args]
            done = subprocess.run(command, capture_output=True, timeout=120)  # noqa: S603
            return done.returncode, done.stdout.decode("utf-8", "replace")

        site = self.venv(self.root / "Mon venv é", os.name == "nt")
        self.package(site, "Sain", "1.0")
        self.write(site / "seul-1.0.egg-info", "Name: seul\nVersion: 1.0\n")
        self.write(site / "vieux-1.0.egg/EGG-INFO/PKG-INFO", "Name: vieux\nVersion: 1.0\n")
        code, out = run()
        self.assertEqual((code, json.loads(out)["paquets_lus"]), (0, 3))
        self.write(site / "casse-1.dist-info/METADATA", "rien\n")
        self.assertEqual(run()[0], 2)
        self.package(site, "Okx_MCP", "0.1.0")
        self.package(site, "phantom.mcp", "9.0")
        code, out = run()
        found = {x["nom"]: x["statut"] for x in json.loads(out)["refuses"]}
        self.assertEqual((code, found), (1, {"okx-mcp": "BLOCKED", "phantom-mcp": "SUSPICIOUS"}))
        self.assertEqual(run("-Registry", str(self.root / "absent.json"))[0], 2)


if __name__ == "__main__":
    unittest.main()
