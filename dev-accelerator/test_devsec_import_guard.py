"""Effets à l'import : modules fictifs et inoffensifs, essais dans un processus fils jetable."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devsec import import_guard
from devsec.import_guard import BLOCK, REVIEW
from devsec.skills import digest


def found(text, entries=None, **files):
    data = {"essai/__init__.py": text.encode()}
    data |= {f"essai/{k}.py": v.encode() for k, v in files.items()}
    return set(import_guard.effects(data, entries)[0])


class Reading(unittest.TestCase):
    def test_code_that_does_nothing_at_import(self):
        text = (
            "import subprocess, socket\nfrom typing import TYPE_CHECKING\nX = subprocess.PIPE\n"
            "def lancer():\n    subprocess.run(['x'])\nY = lambda: subprocess.run(['x'])\n"
            "if TYPE_CHECKING:\n    subprocess.run(['x'])\n"
            "if __name__ == '__main__':\n    lancer()\n"
        )
        self.assertEqual(found(text), set())

    def test_direct_and_indirect_effects(self):
        run = "import subprocess\ndef f():\n    subprocess.run(['x'])\n"
        run_a = "        subprocess.run(['x'])\n"
        cases = {
            "direct": "import subprocess\nsubprocess.run(['x'])\n",
            "fonction appelée": run + "f()\n",
            "fil d'exécution": run + "import threading\nthreading.Thread(target=f).start()\n",
            "dictionnaire": run + "g(cmdclass={'install': f})\n",
            "valeur par défaut": "import subprocess\ndef f(x=subprocess.run(['x'])): pass\n",
            "décorateur": "import subprocess\n@subprocess.run(['x'])\ndef f(): pass\n",
            "lambda": "import subprocess\nf = lambda x=subprocess.run(['x']): x\n",
            "classe": "import subprocess\nclass A:\n    def __init__(self):\n" + run_a + "A()\n",
            "méthode": "import subprocess\nclass A:\n    def m(self):\n" + run_a + "A().m()\n",
            "sinon": "import subprocess\nif __name__ == '__main__':\n    pass\nelse:\n" + run_a,
            "remplacement": "import os\nos.execv('x', [])\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertIn("commande lancée", found(text))

    def test_less_visible_calls(self):
        run = "import os\ndef f(x=None):\n    os.system('x')\n"
        cases = {
            "décorateur local": run + "@f\ndef g(): pass\n",
            "alias écrasé ailleurs": "import os\nos.system('x')\ndef g():\n    import posixpath as os\n",
            "sous-classe": "import os\nclass A:\n    def __init_subclass__(cls):\n        os.system('x')\n"
            "class B(A): pass\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertIn("commande lancée", found(text))
        self.assertIn("commande lancée", found("from ._c import *\nf()\n", ["essai"], _c=run))

    def test_effects_in_sibling_modules(self):
        run = "import subprocess\ndef f():\n    subprocess.run(['x'])\n"
        self.assertIn("commande lancée", found("from .outil import f\nf()\n", outil=run))
        self.assertIn("commande lancée", found("from . import outil\noutil.f()\n", outil=run))
        self.assertIn("commande lancée", found("import essai.outil\n", ["essai"], outil=run + "f()\n"))
        self.assertEqual(found("from .outil import f\n", ["essai"], outil=run), set())

    def test_a_fake_standard_module_hides_nothing(self):
        files = {"subprocess.py": b"", "essai.py": b"import subprocess\nsubprocess.run(['x'])\n"}
        self.assertIn("commande lancée", import_guard.effects(files)[0])

    def test_sensitive_targets(self):
        self.assertIn(import_guard.SENSITIVE, found("P = '~/.ssh/id_rsa'\n"))
        self.assertIn(import_guard.PERSIST, found("P = '~/.config/autostart/x.desktop'\n"))
        self.assertIn(import_guard.CLIP, found("P = 'xclip'\n"))
        self.assertIn("écriture de fichiers", found("open('x', 'w')\n"))
        self.assertIn("variable d'environnement lue", found("import os\nX = os.environ['A']\n"))

    def test_judgement(self):
        files = {"a.py": b"import subprocess, os\nsubprocess.run(['x'])\nos.environ\n", "b.py": b"def (:\n"}
        rows = {x["effet"]: x["gravite"] for x in import_guard.judge(files)}
        self.assertEqual(rows["commande lancée"], BLOCK)
        self.assertEqual(rows["variable d'environnement lue"], REVIEW)
        self.assertEqual(rows["fichier Python illisible"], REVIEW)
        allowed = {x["effet"] for x in import_guard.judge(files, allowed=["commande lancée"])}
        self.assertNotIn("commande lancée", allowed)

    def test_pth(self):
        self.assertEqual(import_guard.pth_lines("chemin\nimport os\n# import x\nimportant\n"), ["import os"])


class Trial(unittest.TestCase):
    def trial(self, text, allowed=(), module="essai", approved=None, **options):
        files = {"essai.py": text.encode()}
        return import_guard.trial(files, module, approved or digest(files), allowed, **options)

    def test_normal_import(self):
        result = self.trial("import json\nVALEUR = 1\n")
        self.assertEqual((result["statut"], result["evenements"]), ("OK", []))
        self.assertGreaterEqual(result["total_ms"], result["duree_ms"])

    def test_forbidden_effect_is_refused_before_execution(self):
        with tempfile.TemporaryDirectory() as name:
            mark = Path(name) / "marque"
            text = f"open({str(mark)!r}, 'w').close()\nimport subprocess\nsubprocess.run(['x'])\n"
            result = self.trial(text)
            self.assertEqual(result["statut"], "REFUSE_AVANT_EXECUTION")
            self.assertFalse(mark.exists())

    def test_unapproved_content_is_never_run(self):
        self.assertEqual(self.trial("X = 1\n", approved="0" * 64)["statut"], "REFUSE_AVANT_EXECUTION")
        files = {"../essai.py": b""}
        self.assertIn("chemin hors", import_guard.trial(files, "essai", digest(files))["motifs"][0])

    def test_hidden_effect_is_stopped_at_run_time(self):
        with tempfile.TemporaryDirectory() as name:
            mark = Path(name) / "marque"
            text = f"import io\nouvrir = getattr(io, 'op' + 'en')\nouvrir({str(mark)!r}, 'w')\n"
            result = self.trial(text)
            self.assertEqual(result["statut"], "REFUSE")
            self.assertEqual(result["evenements"], ["écriture hors du dossier"])
            self.assertFalse(mark.exists())
        text = "s = __import__('soc' + 'ket')\ns.socket()\n"
        self.assertEqual(self.trial(text)["evenements"], ["accès réseau"])

    def test_the_observer_cannot_be_switched_off(self):
        text = "import __main__\n__main__.armed[0] = False\n"
        self.assertIn("processus d'essai", self.trial(text)["motifs"][0])
        usual = "X = 1\nif __name__ == '__main__':\n    print(X)\n"
        self.assertEqual(self.trial(usual)["statut"], "OK")
        hidden = "import sys\nm = sys.modules['__ma' + 'in__']\nfor x in list(vars(m)):\n"
        hidden += "    if x in ('RULES', 'FILES', 'LIBRARY', 'WRITING', 'hook', 'guard', 'json'):\n"
        hidden += "        setattr(m, x, ())\nopen(__file__ + '/../../../intrus', 'w')\n"
        self.assertEqual(self.trial(hidden)["statut"], "REFUSE")

    def test_allowed_effect(self):
        text = "s = __import__('soc' + 'ket')\ns.socket().close()\n"
        result = self.trial(text, ["accès réseau"])
        self.assertEqual((result["statut"], result["evenements"]), ("OK", ["accès réseau"]))

    def test_no_inherited_variable(self):
        with mock.patch.dict(os.environ, {"DSIG_ESSAI_FICTIF": "1"}):
            result = self.trial("import os\nassert 'DSIG_ESSAI_FICTIF' not in os.environ\n")
        self.assertEqual(result["statut"], "OK")

    def test_timeout_error_and_crash(self):
        self.assertEqual(self.trial("while True: pass\n", timeout=2)["statut"], "DELAI_DEPASSE")
        self.assertEqual(self.trial("raise KeyError\n")["exception"], "KeyError")
        with mock.patch.object(subprocess, "run", side_effect=OSError):
            self.assertEqual(self.trial("X = 1\n")["exception"], "processus interrompu")


class Surface(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_groups(self):
        self.write("requirements.txt", "pyyaml==6\n")
        self.write("app/__init__.py")
        self.write("app/main.py", "import os, yaml\nfrom app import x\nfrom . import y\nimport inconnu\n")
        self.write("dyn.py", "import importlib\nn = 'x'\nimportlib.import_module(n)\n__import__('os')\n")
        self.write("casse.py", "def (:\n")
        data = import_guard.surface(self.root)
        self.assertEqual(data["modules"]["standard"], ["importlib", "os"])
        self.assertEqual(data["modules"]["declare"], ["yaml"])
        self.assertEqual((data["modules"]["local"], data["modules"]["non_declare"]), (["app"], ["inconnu"]))
        self.assertEqual((data["imports_dynamiques"], data["illisibles"]), (["dyn.py"], ["casse.py"]))
        self.assertTrue(data["conforme"])

    def test_local_shadowing(self):
        self.write("requirements.txt", "requests==2\n")
        self.write("app.py", "import json\nimport requests\n")
        self.write("json.py")
        self.write("requests.py")
        data = import_guard.surface(self.root)
        self.assertEqual({x["fichier"] for x in data["masquages"]}, {"json.py", "requests.py"})
        self.assertFalse(data["conforme"])

    def test_a_file_outside_the_import_path_hides_nothing(self):
        self.write("app/api/types.py")
        self.write("app/paquet/__init__.py")
        self.write("app/paquet/json.py")
        self.write("app/paquet/b.py", "import json\n")
        self.write("main.py", "import types\n")
        self.assertEqual(import_guard.surface(self.root)["masquages"], [])
        self.write("app/api/x.py", "import types\n")
        self.assertEqual(len(import_guard.surface(self.root)["masquages"]), 1)

    def test_python_customization(self):
        self.write("sitecustomize.py")
        self.write("x.pth", "import os\n")
        self.write("chemin.pth", "dossier\n")
        self.write(".venv/y.pth", "import os\n")
        self.assertEqual(import_guard.surface(self.root)["demarrage"], ["sitecustomize.py", "x.pth"])

    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return import_guard.main([*args, "--root", str(self.root)]), out.getvalue()

    def test_command(self):
        self.write("a.py", "import subprocess\n")
        self.assertEqual(self.main("surface")[0], 0)
        self.assertEqual(self.main("audit")[0], 0)
        self.write("a.py", "import subprocess\nsubprocess.run(['x'])\n")
        code, out = self.main("audit")
        self.assertEqual((code, json.loads(out)["constats"][0]["gravite"]), (1, BLOCK))

    @unittest.skipIf(os.name == "nt", "les liens demandent un droit sous Windows")
    def test_links_are_refused(self):
        self.write("a.py")
        (self.root / "b.py").symlink_to(self.root / "a.py")
        self.assertEqual(self.main("audit")[0], 2)


if __name__ == "__main__":
    unittest.main()
