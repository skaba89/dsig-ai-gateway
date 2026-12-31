"""Archives et installations : paquets fictifs construits en mémoire. Rien n'est installé par ces tests."""

import contextlib
import gzip
import io
import json
import lzma
import re
import sys
import tarfile
import tempfile
import time
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from devsec import hook, install_guard, install_lab, mcpgate, package_inspect, pycompat, quarantine
from devsec.install_lab import NAME, sdist, wheel

MARK = "a" * 64
EMPTY = {"schema": 1, "entrees": []}
BAD = {"id": "pypi/fictif", "ecosysteme": "pypi", "nom": "fictif", "versions": "", "statut": "BLOCKED"}
REGISTRY = {"schema": 1, "entrees": [BAD | {"malveillant": True, "avis": ["MAL-2026-1"]}]}


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        return self.root / name

    def inspect(self, path, registry=EMPTY, expected=None):
        report = package_inspect.inspect(path, registry, expected)
        return report["decision"], " | ".join(x["motif"] for x in report["constats"])

    def zip(self, name, files):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(self.root / name, "w", zipfile.ZIP_DEFLATED) as archive:
                for item, body in files:
                    archive.writestr(item, body)
        return self.root / name


class Wheel(Folder):
    def test_harmless_wheel(self):
        path = wheel(self.root)
        self.assertEqual(self.inspect(path), ("SANS_CONSTAT", ""))

    def test_hash_and_quarantine(self):
        path = wheel(self.root)
        self.assertEqual(self.inspect(path, expected="0" * 64)[0], "REFUSE")
        entry = BAD | {"nom": NAME.replace("_", "-")}
        self.assertIn("quarantaine", self.inspect(path, {"schema": 1, "entrees": [entry]})[1])

    def test_record(self):
        self.assertIn("différente de RECORD", self.inspect(wheel(self.root, bad_record=True))[1])
        path = wheel(self.root)
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("intrus.py", "")
        self.assertIn("absent de RECORD", self.inspect(path)[1])
        info = f"{NAME}-1.0.dist-info"
        path = self.zip(path.name, [(f"{info}/RECORD", "perdu.py,sha256=x,1\n"), (f"{info}/METADATA", "")])
        text = self.inspect(path)[1]
        self.assertIn("mais absent", text)
        self.assertIn("nom ou version absent", text)
        self.assertIn("WHEEL absent", text)

    def test_metadata_must_match_the_name(self):
        info = f"{NAME}-1.0.dist-info/METADATA"
        path = wheel(self.root, {info: "Metadata-Version: 2.1\nName: autre\nVersion: 2.0\n"})
        text = self.inspect(path)[1]
        self.assertIn("nom différent", text)
        self.assertIn("version différente", text)

    def test_startup_code(self):
        decision, text = self.inspect(wheel(self.root, {"x.pth": "import os\n"}))
        self.assertEqual((decision, "démarrage de Python" in text), ("REFUSE", True))
        self.assertEqual(self.inspect(wheel(self.root, {"x.pth": "dossier\n"}))[0], "A_REVOIR")
        data = f"{NAME}-1.0.data/purelib/sitecustomize.py"
        self.assertIn("personnalisation globale", self.inspect(wheel(self.root, {data: ""}))[1])

    def test_entry_points_native_code_and_data(self):
        extra = {
            f"{NAME}-1.0.dist-info/entry_points.txt": "[console_scripts]\noutil = x:y\n",
            f"{NAME}-1.0.data/scripts/outil": "x",
            f"{NAME}/natif.so": "x",
        }
        decision, text = self.inspect(wheel(self.root, extra))
        self.assertEqual(decision, "A_REVOIR")
        for word in ("console_scripts", "point d'entrée : outil", "hors du dossier", "code natif"):
            self.assertIn(word, text)

    def test_dependencies(self):
        meta = "Requires-Dist: fictif==1\nRequires-Dist: ???\nRequires-Dist: x @ https://exemple.invalid/x\n"
        decision, text = self.inspect(wheel(self.root, meta=meta), REGISTRY)
        self.assertEqual(decision, "REFUSE")
        for word in ("refusée : fictif", "illisible", "hors du registre"):
            self.assertIn(word, text)

    def test_import_effects(self):
        text = "import subprocess\nsubprocess.run(['x'])\n"
        self.assertIn("à l'import", self.inspect(wheel(self.root, {f"{NAME}/__init__.py": text}))[1])

    def test_unusual_install_folders(self):
        decision, text = self.inspect(wheel(self.root, {"autre.data/purelib/x.pth": "import os\n"}))
        self.assertEqual((decision, "inattendu" in text), ("REFUSE", True))
        twice = {f"{NAME}-1.0.data/purelib/{NAME}/__init__.py": "x = 1\n"}
        self.assertIn("deux contenus", self.inspect(wheel(self.root, twice))[1])
        self.assertEqual(self.inspect(wheel(self.root, {"x.pth": "\ufeffimport os\n"}))[0], "REFUSE")

    def test_nothing_executable_is_left_unmentioned(self):
        run = "import os\nos.system('true')\n"
        for name in ("espace/outil/__init__.py", "espace/outil.py", "seul.py"):
            self.assertEqual(self.inspect(wheel(self.root, {name: run}))[0], "REFUSE", name)
        for name in ("cli.py", "templates/projet/manage.py"):
            decision, text = self.inspect(wheel(self.root, {f"{NAME}/{name}": run}))
            self.assertEqual((decision, "sous-module" in text), ("A_REVOIR", True))
        for name in (
            "sitecustomize/__init__.py",
            "sitecustomize.pyc",
            "usercustomize.so",
            "autre/__init__.pyc",
        ):
            self.assertEqual(self.inspect(wheel(self.root, {name: ""}))[0], "REFUSE", name)
        cached = {f"{NAME}/__pycache__/__init__.cpython-313.pyc": ""}
        self.assertEqual(self.inspect(wheel(self.root, cached))[0], "A_REVOIR")

    def test_metadata_is_read_like_pip_does(self):
        for text in ("Requires-Dist:fictif\n", "Requires-Dist:\n fictif\n"):
            self.assertIn("refusée : fictif", self.inspect(wheel(self.root, meta=text), REGISTRY)[1])
        info = f"Metadata-Version: 2.1\nName: {NAME}\nVersion: 1.0\nRequires-Dist: fictif\n"
        self.assertIn("refusée", self.inspect(sdist(self.root, {"PKG-INFO": info}), REGISTRY)[1])

    def test_equal_versions(self):
        for one, two, same in (
            ("1.0b1", "1.0.beta1", 1),
            ("2024.1.5", "2024.01.05", 1),
            ("1.0", "1.0.0", 1),
            ("1.0", "1.1", 0),
            ("1.0", "x y", 0),
        ):
            self.assertEqual(package_inspect._same(one, two), bool(same), (one, two))

    def test_hostile_content_does_not_stop_the_batch(self):
        path = sdist(self.root, {"pyproject.toml": "build-system = 1\n"})
        self.assertEqual(self.inspect(path)[0], "REFUSE")
        for error in (RecursionError, lzma.LZMAError):
            with mock.patch.object(package_inspect, "_sdist", side_effect=error):
                self.assertIn("interrompue", self.inspect(path)[1])

    def test_only_one_metadata_folder(self):
        self.assertIn("un seul dossier", self.inspect(wheel(self.root, {"b-1.dist-info/METADATA": ""}))[1])


class Archive(Folder):
    name = "essai-1.0-py3-none-any.whl"

    def refused(self, path):
        with self.assertRaises(package_inspect.Refused) as seen:
            package_inspect.read(path)
        return str(seen.exception)

    def test_invalid_paths(self):
        for name in ("../x", "/x", "a\\b", "C:/x", "a/../b", "a//b"):
            with self.subTest(name):
                path = self.zip(self.name, [(name.replace("\\", "/"), "")])
                if "\\" in name:  # sous Windows, zipfile corrige ce nom à l'écriture comme à la lecture
                    path.write_bytes(path.read_bytes().replace(b"a/b", b"a\\b"))
                self.assertIn("chemin invalide", self.refused(path))

    def test_links_duplicates_and_encryption(self):
        link = zipfile.ZipInfo("lien")
        link.external_attr = 0o120777 << 16
        self.assertIn("lien", self.refused(self.zip(self.name, [(link, "x")])))
        self.assertIn("double", self.refused(self.zip(self.name, [("a.py", ""), ("A.py", "")])))
        path = self.zip(self.name, [("a", "x")])
        data = bytearray(path.read_bytes())
        data[data.rindex(b"PK\x01\x02") + 8] |= 1
        path.write_bytes(data)
        self.assertIn("chiffrée", self.refused(path))

    def test_decompression_limits(self):
        big = b"0" * (8 << 20)
        self.assertIn("disproportionnée", self.refused(self.zip(self.name, [("a", big)])))
        path = self.root / "essai-1.0.tar.gz"
        path.write_bytes(gzip.compress(big * 4))
        with tarfile.open(path, "w:gz") as archive:
            item = tarfile.TarInfo("a")
            item.size = len(big)
            archive.addfile(item, io.BytesIO(big))
        self.assertIn("disproportionnée", self.refused(path))
        with mock.patch.object(package_inspect, "MAX_FILE", 10):
            self.assertIn("volumineux", self.refused(path))
        with mock.patch.object(package_inspect, "MAX_FILES", 0):
            self.assertIn("trop de fichiers", self.refused(path))
            self.assertIn("trop de fichiers", self.refused(self.zip(self.name, [("a", "x")])))
        with mock.patch.object(package_inspect, "MAX_ARCHIVE", 10):
            self.assertIn("trop volumineuse", self.refused(path))

    def test_unreadable(self):
        for name in (self.name, "essai-1.0.tar.gz"):
            self.assertIn("corrompue", self.refused(self.write(name, "texte")))
        self.assertIn("format", self.refused(self.write("essai.rar", "x")))
        self.assertIn("ordinaire", self.refused(self.root / "absent.whl"))
        self.assertIn("vide", self.refused(self.zip(self.name, [("dossier/", "")])))
        self.assertIn("non conforme", self.inspect(self.write("nom.whl", "x"))[1])

    def test_tar_special_files_and_folders(self):
        path = self.root / "essai-1.0.tar.gz"
        for kind, word in ((tarfile.SYMTYPE, "lien"), (tarfile.DIRTYPE, "vide")):
            with tarfile.open(path, "w:gz") as archive:
                item = tarfile.TarInfo("a")
                item.type = kind
                archive.addfile(item)
            self.assertIn(word, self.refused(path))


class Source(Folder):
    build = '[build-system]\nrequires=["setuptools","fictif","moteur-inconnu","???"]\nbackend-path=["."]\n'

    def test_setup_script(self):
        text = (
            "import subprocess\nfrom setuptools import setup\nclass Pose:\n    def run(self):\n"
            "        subprocess.run(['x'])\nsetup(cmdclass={'install': Pose})\n"
        )
        decision, reasons = self.inspect(sdist(self.root, {"setup.py": text}))
        self.assertEqual((decision, "à la construction, commande lancée" in reasons), ("REFUSE", True))

    def test_harmless_source_still_needs_review(self):
        files = {"setup.py": "from setuptools import setup\nsetup()\n", "src/essai/__init__.py": ""}
        self.assertEqual(self.inspect(sdist(self.root, files))[0], "A_REVOIR")

    @unittest.skipUnless(sys.version_info >= (3, 11), "tomllib absent de Python 3.10")
    def test_forbidden_build_dependency(self):
        decision, text = self.inspect(sdist(self.root, {"pyproject.toml": self.build}), REGISTRY)
        self.assertEqual(decision, "REFUSE")
        for word in ("refusée : fictif", "approuver : moteur-inconnu", "fourni par l'archive"):
            self.assertIn(word, text)
        self.assertNotIn("approuver : setuptools", text)

    def test_unreadable_project_file(self):
        path = sdist(self.root, {"pyproject.toml": "["})
        self.assertIn("pyproject.toml illisible", self.inspect(path)[1])
        with mock.patch.object(package_inspect.configs, "tomllib", None):
            self.assertIn("pyproject.toml illisible", self.inspect(path)[1])

    def test_single_root(self):
        path = self.root / "essai-1.0.zip"
        self.zip(path.name, [("a/x", ""), ("b/x", "")])
        self.assertIn("un seul dossier racine", self.inspect(path)[1])


class Guard(Folder):
    def test_refusal(self):
        def refusal(text):
            return install_guard.refusal(text.split(), self.root, REGISTRY)

        self.write("a.txt", "-r b.txt\nautre==1\n")
        self.write("b.txt", "Fictif==1\n")
        self.assertIn("fictif", refusal("pip install -r a.txt"))
        self.assertIn("fictif", refusal("uvx Fictif@1.0"))
        self.assertIsInstance(refusal("pip install -r absent.txt"), install_guard.Doubt)
        self.assertIsNone(refusal("pip install autre"))
        self.assertIsNone(refusal("git status"))

    def test_unreadable_registry_refuses(self):
        with mock.patch.object(quarantine, "current", side_effect=ValueError):
            self.assertIn("illisible", install_guard.refusal(["pip", "install", "x"]))

    def test_malformed_registry_refuses(self):
        for data in ({}, [], {"schema": 1}, {"schema": 1, "entrees": [BAD | {"statut": "blocked"}]}):
            path = self.write("registre.json", json.dumps(data))
            with self.subTest(data), mock.patch.object(quarantine, "REGISTRY", path):
                self.assertIn("illisible", hook.judge("pip install autre", str(self.root)))
                self.assertIn("illisible", mcpgate._quarantined({"ecosystem": "pypi", "package": "x"}))

    def test_everyday_commands_do_not_slip_through(self):
        npm = {
            "id": "npm/@fic/tif",
            "ecosysteme": "npm",
            "nom": "@fic/tif",
            "versions": "",
            "statut": "BLOCKED",
        }
        rows = {"schema": 1, "entrees": [BAD, npm, npm | {"id": "npm/fictif", "nom": "fictif"}]}
        (self.root / "sub").mkdir()
        self.write("sub/r.txt", "fictif==1.0\n")
        (self.root / "r16.txt").write_text("fictif==1.0\n", "utf-16")
        self.write("inclus.txt", "-rsub/r.txt\n" + "-r inclus.txt\n" * 12)
        self.write("long.txt", "--requirement=sub/r.txt\n")
        refused = r"""
            cd sub && pip install -r r.txt
            pip install -r r16.txt
            pip install -qr sub/r.txt
            pip install -Ursub/r.txt
            pip install --req sub/r.txt
            pip install --pre -Ubr sub/r.txt
            pip install -r $PWD/sub/r.txt
            pip install git+https://exemple.invalid/x/fictif
            npm update fictif
            npm install-test fictif
            yarn up fictif
            bun a fictif
            sudo bash -c "pip install fictif"
            pip install -r inclus.txt
            pip install -r long.txt
            uv pip sync sub/r.txt
            uvx fictif@latest
            uv tool run fictif@latest
            poetry add fictif@^1.0
            npm install -f fictif
            pipx install -f fictif
            npx -p fictif cmd
            npm exec -p @fic/tif cmd
            npm install autre@npm:fictif@1.0.0
            npm install https://registry.npmjs.org/fictif/-/fictif-1.0.0.tgz
            npm install https://registry.npmjs.org/@fic%2ftif/-/tif-1.0.0.tgz
            pip install https://exemple.invalid/fictif-1.0.tar.bz2
            pip install git+https://exemple.invalid/x/fictif.git@v1
            pnpm --filter web add fictif
            npm -w web install fictif
            npm --loglevel silent install fictif
            uv --color never add fictif
            yarn global add fictif
            yarn workspace web add fictif
            npm in fictif
            npm isntall fictif
            python -mpip install fictif
            uvx pip install fictif
            .venv\Scripts\pip.exe install fictif
            C:\Python312\Scripts\pip.exe install fictif
            echo `pip install fictif`
            echo "$(pip install fictif)"
            eval "pip install fictif"
        """
        self.write("registre.json", json.dumps(rows))
        with mock.patch.object(quarantine, "current", return_value=rows):
            for text in filter(None, map(str.strip, refused.splitlines())):
                with self.subTest(text):
                    self.assertIn("fic", hook.judge(text, str(self.root)) or "")
            for text in (
                "uv run pytest -rA tests",
                "pip uninstall fictif",
                "npm run build",
                "uv run python fictif/serveur.py",
                "git commit -m 'retirer fictif'",
                "pip install ./fictif_local autre[x]>=2",
            ):
                with self.subTest(text):
                    self.assertIsNone(hook.judge(text, str(self.root)))

    def test_everyday_commands_are_left_alone(self):
        self.write("ok.txt", "autre==1\n")
        root = str(self.root)
        for text in (
            'sudo ls && bash -c "echo ok"',
            'time make && echo "$(git rev-parse HEAD)"',
            'sudo bash -c "pip install -r ok.txt"',
            'timeout 60 bash -c "git status"',
            'git commit -m "docs\n\nLancer pip install -r requirements.txt\npuis tester"',
            'git commit -m "utiliser \\"pip install -r x.txt\\" ici"',
            "cat > Dockerfile <<'FIN'\nRUN pip install -r /app/requirements.txt\nFIN",
            'pip install -r "$PWD/ok.txt"',
        ):
            with self.subTest(text):
                self.assertIsNone(hook.judge(text, root))
        self.assertIsNone(hook.judge("git commit -m 'Explique `git push --force` interdit'", root))
        start = time.monotonic()
        lines = "\n".join(f"cout << v{x};" for x in range(3000))
        self.assertIsNone(hook.judge(f"git commit -m '{lines}'", root))
        self.assertLess(time.monotonic() - start, 5)
        for text in (
            "# don't use\npip install okx-mcp\n# that's all",
            "cat <<FIN\n$(pip install okx-mcp)\nFIN",
            "cat <<FIN\n`pip install okx-mcp`\nFIN",
            "cat <<'FIN'\nit's\nFIN\npip install okx-mcp",
            "cat <<A <<B\nx\nA\ny\nB\npip install okx-mcp",
            "cat <<FIN\npip install okx-mcp",
            "echo $((1<<2))\npip install okx-mcp\n2",
            "echo $((1<<x))\npip install okx-mcp\nx",
            'cat <<< "x"; pip install okx-mcp',
            'echo "$(echo "$(pip install okx-mcp)")"',
            "echo ')' # (\npip install okx-mcp",
        ):
            with self.subTest(text):
                self.assertIn("okx-mcp", hook.judge(text, root) or "")
        self.assertIn("forcée", hook.judge("# don't\ngit push --force origin main\n# it's", root))
        message = "git commit -m \"$(cat <<'FIN'\nIt's (a: pip install okx-mcp\nFIN\n)\""
        self.assertIsNone(hook.judge(message, root))
        for text in ("cat <<FIN | bash\npip install okx-mcp\nFIN", "ls\npip install okx-mcp"):
            self.assertIn("okx-mcp", hook.judge(text, root))

    def test_a_doubt_is_put_to_a_person(self):
        root = str(self.root)
        for text in (
            "git clone x && cd p && pip install -r requirements.txt",
            "docker run --rm img pip install -r /app/requirements.txt",
        ):
            self.assertIsInstance(hook.judge(text, root), install_guard.Doubt)
        # Un refus établi l'emporte sur un doute, quel que soit l'ordre.
        self.assertIn("refusée", hook.judge("pip install -r absent.txt; pip install okx-mcp", root))
        self.assertNotIsInstance(
            hook.judge("pip install -r absent.txt; pip install okx-mcp", root), install_guard.Doubt
        )
        for agent, verdict in (("claude", "ask"), ("cursor", "ask"), ("codex", "deny")):
            event = {"command": "pip install -r absent.txt", "cwd": root}
            event["tool_input"] = {"command": event["command"]}
            out, stream = io.StringIO(), io.TextIOWrapper(io.BytesIO(json.dumps(event).encode()))
            with mock.patch.object(sys, "stdin", stream), contextlib.redirect_stdout(out):
                hook.main([agent])
            self.assertIn(f'"{verdict}"', out.getvalue(), agent)

    def test_assistant_hook(self):
        reason = hook.judge("cd /tmp && FOO=1 pip install okx-mcp==0.1.0", str(self.root))
        self.assertIn("dépendance refusée", reason)
        for agent in ("claude", "codex", "cursor"):
            self.assertIn("INSTALL-TIME-SECURITY-POLICY", json.dumps(hook.answer(agent, reason)))
        self.assertIsNone(hook.judge("pip install autre==1", str(self.root)))

    def test_isolated_install_refuses_quarantined_pins(self):
        lock = self.write("verrou.txt", f"okx-mcp==0.1.0 --hash=sha256:{MARK}\n")
        with self.assertRaisesRegex(ValueError, "dépendance refusée"):
            pycompat.plan("okx-mcp", "0.1.0", sys.executable, lock)

    def test_plan(self):
        path = self.write("p.txt", f"fictif==1\nautre==1 --hash=sha256:{MARK}\n./local\nlibre\n")
        data = install_guard.plan(path, REGISTRY)
        self.assertEqual((data["decision"], data["executable"]), ("REFUSE", False))
        self.assertEqual([x["decision"] for x in data["dependances"]], ["REFUSE"] + ["A_REVOIR"] * 3)
        self.assertEqual(install_guard.plan(self.write("v.txt", ""), REGISTRY)["decision"], "A_REVOIR")

    def test_plan_accepts_only_a_complete_approval(self):
        path = self.write("p.txt", f"autre==1 --hash=sha256:{MARK}\n")
        with mock.patch.object(install_guard.pydeps, "judge", return_value=("APPROUVE", [])):
            self.assertEqual(install_guard.plan(path, REGISTRY)["decision"], "ADMIS")
            self.write("p.txt", f"-i https://exemple.invalid\nautre==1 --hash=sha256:{MARK}\n")
            self.assertEqual(install_guard.plan(path, REGISTRY)["decision"], "A_REVOIR")

    def test_commands(self):
        def run(module, *args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                return module.main([str(x) for x in args])

        path = self.write("p.txt", "okx-mcp==0.1.0\n")
        self.assertEqual(run(install_guard, path), 1)
        self.assertEqual(run(install_guard, self.write("q.txt", "autre==1\n")), 0)
        self.assertEqual(run(install_guard, self.root / "absent"), 2)
        good = wheel(self.root)
        self.assertEqual(run(package_inspect, good), 0)
        self.assertEqual(run(package_inspect, good, "--sha256", MARK), 1)
        self.assertEqual(run(package_inspect, good, "--registry", self.root / "absent"), 2)
        with self.assertRaises(SystemExit):
            run(package_inspect, good, good, "--sha256", MARK)


class Laboratory(Folder):
    def test_open_network_is_refused(self):
        with mock.patch.object(install_lab, "network_is_closed", return_value=False):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(install_lab.main([]), 2)
        self.assertIn("BLOCKED", err.getvalue())

    def test_report(self):
        path = self.root / "labo.json"
        for good in (True, False):
            rows = [{"cas": "essai", "ok": good}]
            with (
                mock.patch.object(install_lab, "network_is_closed", return_value=True),
                mock.patch.object(install_lab, "scenario", return_value=rows),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(install_lab.main(["--sortie", str(path)]), int(not good))
        self.assertEqual(json.loads(path.read_text("utf-8"))["statut"], "FAIL")

    def test_fixtures_are_harmless(self):
        text = install_lab._BACKEND + install_lab.MARK
        self.assertNotRegex(text, r"socket|subprocess|urllib|http|environ\b(?!\['DSIG_MARQUEUR'\])")
        self.assertTrue(re.fullmatch(r"dsig_labo_\w+", NAME))


if __name__ == "__main__":
    unittest.main()
