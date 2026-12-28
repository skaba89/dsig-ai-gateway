"""Interpréteurs et installation réels dans un dossier temporaire, avec une roue locale factice."""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from devsec import pycompat

HERE = ".".join(map(str, sys.version_info[:2]))
GIT = {"mcp-server-git": {"version": "2026.12.25", "requires_python": ">=3.11"}}


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "Projet été"
        self.home = self.root.parent / "compte"
        self.root.mkdir()
        self.home.mkdir()

    def servers(self, **table):
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": table}), encoding="utf-8")


class Matrix(unittest.TestCase):
    def test_published_matrix(self):
        rows = pycompat.matrix()
        git = next(v for k, v in rows.items() if k.startswith("mcp-server-git "))
        self.assertEqual(git, {"3.10": "NON", "3.11": "OUI", "3.12": "OUI", "3.13": "OUI", "3.14": "OUI"})

    def test_missing_metadata_is_unknown(self):
        rows = pycompat.matrix(
            {
                "a": {"version": "1", "requires_python": None},
                "b": {"version": "1", "requires_python": "n'importe"},
            },
            ("3.12",),
        )
        self.assertEqual(rows, {"a 1": {"3.12": "UNKNOWN"}, "b 1": {"3.12": "UNKNOWN"}})


class Doctor(Folder):
    def codes(self, **options):
        report = pycompat.doctor(self.root, self.home, packages=GIT, **options)
        self.assertEqual(report["modifications"], 0)
        return [x["code"] for x in report["constats"]]

    def test_real_interpreter_is_found(self):
        folder = str(Path(sys.executable).parent)
        found, _ = pycompat.interpreters({"PATH": os.pathsep.join([folder, str(self.root / "absent"), ""])})
        self.assertIn(HERE, [".".join(x["version"].split(".")[:2]) for x in found])
        self.assertNotIn(str(Path.home()), json.dumps(found))

    def fake(self, *rows, broken=()):
        rows = [{"version": x, "venv": False, "preversion": False, "sans_gil": False} for x in rows]
        return mock.patch.object(pycompat, "interpreters", return_value=(rows, list(broken)))

    def test_findings(self):
        with self.fake():
            self.assertEqual(self.codes(), ["interpreteur-absent"])
        with self.fake("3.9.1", broken=["python3"]):
            self.assertEqual(self.codes(), ["version-incompatible", "interpreteur-muet"])
        with self.fake("3.10.9"):
            self.assertEqual(self.codes(), [])
            self.servers(
                git={"command": "uvx", "args": ["mcp-server-git==2026.12.18"]},
                autre={"command": "uvx", "args": ["--python", "3.12", "mcp-server-git==2026.12.25"]},
                vieux={"command": "python3.10", "args": ["-m", "mcp_server_git"]},
                chemin={"command": "uvx", "args": ["-p", "/opt/python", "mcp-server-git==2026.12.25"]},
                flou={"command": "uvx", "args": ["--python", "3.12", "mcp-server-git@latest"]},
                vide={},
                inconnu={"command": "npx", "args": ["x"]},
            )
            self.assertEqual(
                sorted(self.codes()),
                sorted(
                    [
                        "paquet-obsolete",
                        "version-incompatible",
                        "version-incompatible",
                        "configuration-incorrecte",
                        "configuration-incorrecte",
                        "conflit-de-versions",
                    ]
                ),
            )
            (self.root / ".mcp.json").write_text("{")
            self.assertEqual(self.codes(), ["configuration-incorrecte"])

    def test_environments(self):
        for name, text in (
            (".venv", "home = /absent\nversion = 3.12.1\n"),
            ("venv", f"home = {self.home}\nversion_info = 3.8.2.final.0\n"),
            ("env", f"home = {self.home}\nversion = 3.12.1\n"),
        ):
            (self.root / name).mkdir()
            (self.root / name / "pyvenv.cfg").write_text(text, encoding="utf-8")
        with self.fake("3.12.1"):
            self.assertEqual(
                self.codes(environ={"VIRTUAL_ENV": str(self.home / "x"), "PATH": ""}),
                ["environnement-casse", "version-incompatible", "mauvais-environnement"],
            )
            self.assertEqual(
                self.codes(environ={"VIRTUAL_ENV": str(self.root / "env")}),
                ["environnement-casse", "version-incompatible"],
            )

    def test_launchers(self):
        real = json.dumps([{"path": sys.executable}, {"path": None}])
        answers = {"py": (0, r" -V:3.12 *  C:\Users\x\Python312\python.exe", ""), "uv": (0, real, "")}
        original = pycompat.run

        def run(command, **options):
            return answers.get(command[0]) or original(command, **options)

        with mock.patch.object(pycompat, "run", side_effect=run):
            found, broken = pycompat.interpreters({"PATH": ""})
            self.assertEqual([x["sources"] for x in found], [["uv"]])
            self.assertEqual(broken, [r"C:\Users\x\Python312\python.exe"])
            answers["uv"] = (0, "[1]", "")
            self.assertEqual(pycompat.interpreters({"PATH": ""})[0], [])
        with mock.patch.object(pycompat, "run", return_value=(0, "pas du JSON", "")):
            self.assertIsNone(pycompat.probe(["x"]))


class Install(Folder):
    def setUp(self):
        super().setUp()
        self.wheels = self.root / "roues"
        self.wheels.mkdir()
        wheel = self.wheels / "dsig_factice-1.0-py3-none-any.whl"
        info = "dsig_factice-1.0.dist-info/"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("dsig_factice.py", "VALEUR = 'été'\n")
            archive.writestr(info + "METADATA", "Metadata-Version: 2.1\nName: dsig-factice\nVersion: 1.0\n")
            archive.writestr(
                info + "WHEEL", "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
            )
            archive.writestr(info + "RECORD", "")
        self.digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        self.lock = self.root / "verrou.txt"
        self.write(f"# verrou\ndsig-factice==1.0 \\\n    --hash=sha256:{self.digest}\n")

    def write(self, text):
        self.lock.write_text(text, encoding="utf-8")

    def plan(self, **options):
        return pycompat.plan(
            "dsig-factice", "1.0", sys.executable, self.lock, self.home / "dsig", self.wheels, **options
        )

    def test_plan_changes_nothing(self):
        steps = self.plan()
        text = json.dumps(steps["etapes"])
        for word in ("--require-hashes", "--only-binary", "--no-deps", "--no-index", "-I"):
            self.assertIn(word, text)
        self.assertEqual(list(self.home.iterdir()), [])
        online = pycompat.plan("dsig-factice", "1.0", "python", self.lock)
        self.assertIn("https://pypi.org/simple", online["etapes"][1])
        self.assertTrue(online["dossier"].is_relative_to(pycompat.user_folder()))

    def test_unsafe_locks_are_refused(self):
        for text in (
            "dsig-factice==1.0\n",
            f"dsig-factice>=1.0 --hash=sha256:{self.digest}\n",
            "-r autre.txt\n",
            f"dsig-factice @ https://h/x.whl --hash=sha256:{self.digest}\n",
            f"dsig-factice==1.1 --hash=sha256:{self.digest}\n",
            "--extra-index-url https://h\n",
            "",
        ):
            with self.subTest(text):
                self.write(text)
                with self.assertRaises(ValueError):
                    self.plan()

    def test_apply_needs_authorization_digest_and_plain_user(self):
        steps = self.plan()
        good = steps["empreinte_verrou"]
        with mock.patch.object(pycompat, "_elevated", return_value=False):
            for reference, digest in ((None, good), ("a b", good), ("PR#1", "autre")):
                with self.assertRaises(PermissionError):
                    pycompat.apply(steps, reference, digest)
            steps["dossier"].mkdir(parents=True)
            with self.assertRaises(FileExistsError):
                pycompat.apply(steps, "PR#1", good)
        with mock.patch.object(pycompat, "_elevated", return_value=True), self.assertRaises(PermissionError):
            pycompat.apply(steps, "PR#1", good)

    def test_real_installation_in_a_disposable_folder(self):
        before = dict(os.environ)
        steps = self.plan()
        with mock.patch.object(pycompat, "_elevated", return_value=False):
            self.assertEqual(pycompat.apply(steps, "ESSAI-T14", steps["empreinte_verrou"])["ok"], True)
        python = steps["etapes"][1][0]
        out = subprocess.run(  # noqa: S603
            [python, "-I", "-c", "import dsig_factice as d;print(ascii(d.VALEUR))"],
            check=True,  # noqa: S603
            capture_output=True,
            text=True,
        ).stdout
        self.assertEqual(out.strip(), ascii("été"))
        self.assertEqual(dict(os.environ), before)

    def test_tampered_wheel_is_rejected(self):
        self.write(f"dsig-factice==1.0 --hash=sha256:{'0' * 64}\n")
        steps = self.plan()
        with mock.patch.object(pycompat, "_elevated", return_value=False):
            result = pycompat.apply(steps, "ESSAI-T14", steps["empreinte_verrou"])
        self.assertFalse(result["ok"])

    def test_command(self):
        common = [
            "install",
            "dsig-factice",
            "1.0",
            str(self.lock),
            "--dossier",
            str(self.home / "d"),
            "--wheels",
            str(self.wheels),
        ]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(pycompat.main(common), 0)
            self.assertEqual(json.loads(out.getvalue())["modifications"], 0)
            self.assertEqual(pycompat.main([*common, "--appliquer"]), 2)
            with mock.patch.object(pycompat, "apply", return_value={"ok": False}):
                self.assertEqual(pycompat.main([*common, "--appliquer"]), 1)
            self.assertEqual(pycompat.main(["matrix"]), 0)
            with mock.patch.object(pycompat, "doctor", return_value={"constats": [1]}):
                self.assertEqual(pycompat.main(["doctor", "--projet"]), 1)
        self.assertIsInstance(pycompat._elevated(), bool)


if __name__ == "__main__":
    unittest.main()
