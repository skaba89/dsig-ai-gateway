import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import guard
import memory
from lanes import git

# Assemblés ici pour que ce fichier ne contienne aucun motif complet.
PAT = "ghp_" + "a" * 36
CLEAN = {"app/ok.py": "def f():\n    return 1\n",
         ".github/workflows/ci.yml": "      - uses: actions/checkout@v7.0.1\n"}
BLOCKED = {
    "jeton ou clé privée": ("app/é a.py", f'x = "{PAT}"\n'),
    "fichier de secrets": ("config/.env", "A=1\n"),
    "action GitHub sans version exacte": (".github/workflows/x.yml", "      - uses: actions/checkout@v7\n"),
    "script distant exécuté sans lecture": ("install.sh", "curl https://example.invalid | " + "sudo bash\n"),
    "marqueur de conflit": ("notes.md", "<" * 7 + " HEAD\n"),
    "fichier de plus de 1 Mo": ("gros.txt", "a\n" * 600_000),
}
REVIEWED = {
    "test ignoré": ("tests/test_b.py", "@pytest.mark." + "skip\ndef test_b(): ...\n"),
    "échec toléré en CI": (".github/workflows/y.yml", "    continue-on-error: " + "true\n"),
    "contrôle désactivé": ("app/c.py", "x = eval('1')  # " + "noqa: S307\n"),
    "image non figée": ("compose.yaml", "    image: ollama/ollama:" + "latest\n"),
    "valeur littérale de secret": ("app/d.py", "password = " + '"correct-horse-battery"\n'),
}


def reasons(entries):
    return [x["motif"] for x in entries]


class Guard(unittest.TestCase):
    def setUp(self):
        self.cwd, self.temp = Path.cwd(), tempfile.TemporaryDirectory()
        os.chdir(self.temp.name)
        for args in (("init", "-q", "-b", "base"), ("config", "user.email", "test@example.invalid"),
                     ("config", "user.name", "test"), ("config", "commit.gpgsign", "false"),
                     ("config", "core.autocrlf", "false")):
            git(*args)
        self.commit({"docs/OWNERSHIP.md": "| Chemin | Propriétaire |\n|---|---|\n| `app/**` | V01 |\n",
                     "tests/test_old.py": "def test_old(): ...\n"})

    def tearDown(self):
        os.chdir(self.cwd)
        self.temp.cleanup()

    def commit(self, files, branch=None):
        if branch:
            git("checkout", "-q", "-B", branch, "base")
        for name, text in files.items():
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A", "-f")
        git("commit", "-qm", "lot")

    def test_clean_branch(self):
        self.commit(CLEAN, "propre")
        found = guard.inspect("base", "propre")
        self.assertEqual((found["bloquant"], found["a_justifier"]), ([], []))
        self.assertEqual(found["proprietaires"]["V01"], ["app/ok.py"])

    def test_each_rule_fires_alone_and_hides_values(self):
        for level, cases in (("bloquant", BLOCKED), ("a_justifier", REVIEWED)):
            for motif, (name, text) in cases.items():
                with self.subTest(motif):
                    self.commit({name: text}, "cas")
                    found = guard.inspect("base", "cas")
                    self.assertEqual(reasons(found["bloquant"] + found["a_justifier"]), [motif])
                    self.assertEqual(found[level][0]["motif"], motif)
                    self.assertNotIn(PAT, str(found))

    def test_removed_lines_are_not_reported(self):
        self.commit({"app/a.py": f'x = "{PAT}"\n'})
        self.commit({"app/a.py": "x = None\n"}, "nettoie")
        self.assertEqual(guard.inspect("base", "nettoie")["bloquant"], [])

    def test_deleted_test_late_branch_empty_diff_and_conflict(self):
        self.commit({"app/z.py": "un\n"}, "un")
        self.commit({"app/z.py": "deux\n"}, "deux")
        self.assertIn("conflit avec deux", reasons(guard.inspect("base", "un", ["deux"])["bloquant"]))
        git("checkout", "-q", "-B", "supprime", "base")
        git("rm", "-q", "tests/test_old.py")
        git("commit", "-qm", "lot")
        self.assertEqual(reasons(guard.inspect("base", "supprime")["a_justifier"]), ["test supprimé"])
        self.assertEqual(guard.inspect("base", "base")["bloquant"][0]["motif"], "aucun changement")
        git("checkout", "-q", "base")
        self.commit({"suite.md": "x\n"})
        self.assertIn("branche en retard sur la base", reasons(guard.inspect("base", "un")["a_justifier"]))


class MemoryCommand(unittest.TestCase):
    def test_empty_field_is_a_plain_error(self):
        stderr = io.StringIO()
        with mock.patch("sys.argv", ["memory.py", "add", " ", "--preuves", "#1", "--pourquoi", "x"]), \
                mock.patch("sys.stdout", io.TextIOWrapper(io.BytesIO())), contextlib.redirect_stderr(stderr):
            stderr.reconfigure = lambda **_: None
            with self.assertRaises(SystemExit) as stop:
                memory.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("une ligne non vide", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
