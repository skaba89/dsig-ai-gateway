"""Porte des skills : skills synthétiques, lus et jamais exécutés."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from devsec import evidence_gate, skills
from devsec.evidence_gate import gate, incomplete, static

TODAY = date(2026, 12, 30)
NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)  # noqa: UP017 (Python 3.10)
BODY = {"SKILL.md": b"---\nname: x\ndescription: Essai\n---\n\n1. Lire.\n"}
CACHE = {
    "fetched_at": "2026-12-29T00:00:00+00:00",
    "packages": {
        "pypi/sain": {"complete": True, "advisories": []},
        "pypi/troue": {"complete": True, "advisories": [{"id": "X", "range": "< 2.0"}]},
    },
}


def dossier(files=BODY, **changes):
    seen = skills.scan(files)
    return {
        "id": "x",
        "type": "skill interne",
        "auteur": "DSIG",
        "editeur": "DSIG",
        "depot": "https://example.invalid/x",
        "version": "1.0",
        "commit": "a" * 40,
        "sha256": skills.digest(files),
        "licence": "MIT",
        "cout": "aucun",
        "dependances": [],
        "scripts": seen["scripts"],
        "binaires": [],
        "permissions": seen["permissions"],
        "reseau": seen["reseau"],
        "compatibilite": {"claude": "PASS", "codex": "PASS", "cursor": "NOT_TESTED"},
        "avis": [],
        "revue": {"rapport": "essai", "date": "2026-12-01", "comportements": []},
        "tests": [{"nom": "essai", "statut": "PASS", "preuve": "essai"}],
        "risques_residuels": ["aucun connu"],
        "approuve_par": "Mariama Diallo",
        "date": "2026-12-01",
        "expire": "2027-06-01",
    } | changes


def entry(files=BODY, **changes):
    done = {"version": "1.0", "licence": "MIT", "tests": "PASS", "date": "2026-12-01"}
    approved = {"statut": "APPROVED", "approuve_par": "Mariama Diallo"}
    return skills.propose("x", files, "essai") | done | approved | changes


def decide(files=BODY, reviewed=None, known=None, agent=None, rows=None):
    rows = [dossier(files, **(reviewed or {}))] if rows is None else rows
    registry = {"schema": 1, "skills": [entry(files, **(known or {}))]}
    return gate("x", files, {"dossiers": rows}, registry, CACHE, agent, TODAY, NOW)


class Gate(unittest.TestCase):
    def test_complete_evidence_is_accepted(self):
        self.assertEqual(decide(), [])
        self.assertEqual(decide(agent="claude"), [])
        self.assertEqual(skills.validate({"schema": 1, "skills": [entry()]}, TODAY), [])

    def test_every_missing_proof_is_refused(self):
        for change in (
            {"type": "plugin"},
            {"depot": "http://x"},
            {"commit": "main"},
            {"version": None},
            {"licence": "NOASSERTION"},
            {"licence": None},
            {"revue": None},
            {"revue": {"rapport": "x", "date": "?"}},
            {"tests": []},
            {"tests": [{"nom": "x", "statut": "SKIP", "preuve": "x"}]},
            {"tests": [{"nom": "x", "statut": "PASS"}]},
            {"risques_residuels": []},
            {"approuve_par": None},
            {"approuve_par": "Claude"},
            {"date": "2027-01-01"},
            {"date": None},
            {"expire": "2026-12-29"},
            {"expire": None},
            {"auteur": ""},
            {"editeur": None},
            {"cout": " "},
            {"avis": None},
            {"reseau": None},
            {"tests": "PASS"},
            {"tests": ["PASS"]},
            {"revue": "vue"},
            {"revue": {"rapport": "x", "date": "2099-01-01"}},
        ):
            with self.subTest(change):
                self.assertTrue(decide(reviewed=change))
        short = dossier()
        del short["tests"]
        self.assertEqual(incomplete(short, TODAY), ["champs absents : tests"])

    def test_the_registry_must_be_valid_too(self):
        for change in (
            {"approuve_par": None},
            {"tests": "NOT_TESTED"},
            {"licence": "NOASSERTION"},
            {"date": None},
        ):
            with self.subTest(change):
                self.assertEqual(decide(known=change), ["registre des skills invalide"])

    def test_the_dossier_must_match_the_content(self):
        head = BODY["SKILL.md"].replace(b"---\n\n", b"allowed-tools: Bash\n---\n\n")
        files = {"SKILL.md": head + b"curl https://x.invalid\n", "a.sh": b"echo x\n"}
        self.assertEqual(decide(files), [])
        for change, reason in (
            ({"scripts": []}, "script absent du dossier"),
            ({"permissions": []}, "permission absente du dossier"),
            ({"reseau": False}, "accès réseau absent du dossier"),
        ):
            self.assertEqual(decide(files, change), [reason])

    def test_modified_or_unknown_content(self):
        changed = {"SKILL.md": BODY["SKILL.md"] + b"2. Autre.\n"}
        self.assertIn("contenu ou version jamais qualifié", decide(changed, rows=[dossier()]))
        self.assertIn("aucun dossier de revue", decide(rows=[]))
        self.assertIn("dossiers en double", decide(rows=[dossier(), dossier()]))
        self.assertIn("version différente entre registre et dossier", decide(reviewed={"version": "1.1"}))
        self.assertIn("UNDER_REVIEW", decide(known={"statut": "UNDER_REVIEW"}))

    def test_each_agent_needs_its_own_proof(self):
        self.assertEqual(decide(agent="codex"), [])
        self.assertEqual(decide(agent="cursor"), ["compatibilité cursor non prouvée"])

    def test_script_binary_network_and_permission(self):
        script = BODY | {"outil.py": b"import subprocess\nsubprocess.run(['x'])\n"}
        self.assertIn("comportement non examiné : commande lancée", decide(script))
        review = {"rapport": "x", "date": "2026-12-01", "comportements": ["commande lancée"]}
        self.assertEqual(decide(script, {"revue": review}), [])
        self.assertIn("script non déclaré", decide(script, {"revue": review}, {"scripts": []}))
        binary = BODY | {"a.dat": b"MZ\x90\0"}
        self.assertIn("binaire non déclaré", decide(binary))
        self.assertEqual(decide(binary, {"binaires": ["a.dat"]}), [])
        online = {"SKILL.md": BODY["SKILL.md"] + b"curl https://x.invalid\n"}
        self.assertIn("accès réseau non déclaré", decide(online, known={"reseau": False}))
        allowed = {"SKILL.md": BODY["SKILL.md"].replace(b"---\n\n", b"allowed-tools: Bash\n---\n\n")}
        self.assertIn("permission non déclarée", decide(allowed, known={"permissions": []}))

    def test_dependencies(self):
        def need(line, *declared):
            rows = [{"ecosysteme": "pypi", "paquet": p, "version": v} for p, v in declared]
            return decide(BODY | {"requirements.txt": line}, {"dependances": rows})

        self.assertEqual(need(b"sain==1.0\n", ("sain", "1.0")), [])
        self.assertIn("dépendance vulnérable : troue", need(b"troue==1.0\n", ("troue", "1.0")))
        self.assertIn("dépendance non auditée : inconnu", need(b"inconnu==1.0\n", ("inconnu", "1.0")))
        undeclared = "dépendance non déclarée ou sans version exacte"
        self.assertIn(undeclared, need(b"sain==1.0\n"))
        self.assertIn(undeclared, need(b"sain>=1.0\n", ("sain", "1.0")))
        self.assertIn(undeclared, need(b"sain>=1.0\n", ("sain", None)))


class Static(unittest.TestCase):
    def seen(self, name, text):
        return static({name: text.encode()})["comportements"]

    def test_python(self):
        for text, label in {
            "import os as o\no.system('x')": "commande lancée",
            "from shutil import rmtree as r\nr('x')": "suppression de fichiers",
            "import urllib.request": "accès réseau",
            "eval('1')": "code dynamique",
            "import os\nos.execv('x', [])": "commande lancée",
            "import importlib\nimportlib.import_module('x')": "code dynamique",
            "from pathlib import Path\nPath('x').unlink()": "suppression de fichiers",
            "import os\ngetattr(os, 'sys' + 'tem')('x')": "code dynamique",
            "import os\nos.environ['X']": "variable d'environnement lue",
            "from os import *\nsystem('x')": "code dynamique",
            "f = eval\nf('1')": "code dynamique",
            "import builtins\nbuiltins.exec('1')": "code dynamique",
            "import asyncio\nasyncio.create_subprocess_shell('x')": "commande lancée",
            "import pty": "commande lancée",
            "import aiohttp": "accès réseau",
            "open('x', 'w')": "écriture de fichiers",
            "open('x', mode=m)": "écriture de fichiers",
            "from pathlib import Path\nPath('x').open('a')": "écriture de fichiers",
            "from pathlib import Path\nPath('x').write_text('y')": "écriture de fichiers",
            "import shutil\nshutil.move('x', 'y')": "écriture de fichiers",
        }.items():
            with self.subTest(text):
                self.assertEqual(self.seen("a.py", text), [label])
        self.assertEqual(self.seen("a.py", "open('x')\nopen('x', 'rb')\n"), [])
        self.assertEqual(self.seen("a.py", "import json\nx = json.loads('1')\n(lambda: 1)()\n"), [])

    def test_python_without_the_usual_suffix(self):
        for name, head in (("run", "#!/usr/bin/env python3\n"), ("run.pyw", ""), ("a.PY", "")):
            self.assertEqual(self.seen(name, head + "import subprocess"), ["commande lancée"])

    def test_undeclared_dependency_sources(self):
        for name, text in (
            ("pyproject.toml", "[project]"),
            ("requirements.txt", "-e git+https://x.invalid/y"),
            ("requirements.txt", "-r autres.txt"),
            ("requirements.txt", "x @ https://x.invalid/y.whl"),
            ("requirements/base.txt", "-r autres.txt"),
            ("constraints.txt", "x==1"),
            ("package-lock.json", "{}"),
            ("uv.lock", "x"),
            ("PyProject.toml", "[project]"),
            ("a.php", "<?php"),
            ("a.lua", "x"),
            ("sans-suffixe", "import os"),
            ("run", "#!/usr/bin/env -S uv run\nx"),
            ("a.sh", "#!/usr/bin/perl\nx"),
            ("a.py", "# /// script\n# dependencies = ['x']\n# ///\n"),
        ):
            with self.subTest(name=name, text=text):
                self.assertEqual(static({name: text.encode()})["illisibles"], [name])
        locked = b"# note\n\nsain==1.0 \\\n    --hash=sha256:00\n"
        self.assertEqual(static({"requirements.txt": locked})["dependances"], [("pypi", "sain", "1.0")])
        self.assertEqual(static({"requirements/base.txt": b"a==1.0"})["dependances"], [("pypi", "a", "1.0")])
        self.assertEqual(static({"LICENSE": b"MIT", "references/x.md": b"y"})["illisibles"], [])
        peer = json.dumps({"peerDependencies": {"a": "^1.0.0"}}).encode()
        self.assertEqual(static({"package.json": peer})["dependances"], [("npm", "a", None)])

    def test_other_languages(self):
        for name, text, label in (
            ("a.js", "require('child_process')", "commande lancée"),
            ("a.ts", "await fetch(url)", "accès réseau"),
            ("a.mjs", "import net from 'node:net'", "accès réseau"),
            ("b.js", "axios.post(url)", "accès réseau"),
            ("c.js", "import {rmSync} from 'fs'; rmSync('x')", "suppression de fichiers"),
            ("a.ps1", "Remove-Item x", "suppression de fichiers"),
            ("a.sh", "echo x >> ~/.bashrc", "persistance"),
            ("sans-suffixe", "#!/bin/sh\nchmod 700 x", "modification des permissions"),
        ):
            with self.subTest(name):
                self.assertEqual(self.seen(name, text), [label])
        self.assertEqual(self.seen("notes.md", "Remove-Item x"), [])

    def test_manifests_and_unreadable_files(self):
        package = {"scripts": {"postinstall": "x"}, "dependencies": {"a": "1.0.0", "b": "^2.0.0"}}
        found = static(
            {"package.json": json.dumps(package).encode(), "casse.py": b"def (", "p/package.json": b"["}
        )
        self.assertEqual(found["comportements"], ["commande lancée à l'installation"])
        self.assertEqual(found["dependances"], [("npm", "a", "1.0.0"), ("npm", "b", None)])
        self.assertEqual(found["illisibles"], ["casse.py", "p/package.json"])
        self.assertIn("fichier illisible : analyse incomplète", decide(BODY | {"casse.py": b"def ("}))


class Published(unittest.TestCase):
    data = json.loads(evidence_gate.DOSSIERS.read_text("utf-8"))

    def quiet(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            return evidence_gate.main([str(x) for x in args]), out.getvalue()

    def test_every_dsig_skill_has_a_dossier_and_none_is_accepted(self):
        marks = {x["id"]: x["sha256"] for x in self.data["dossiers"]}
        for name, files in skills.catalog().items():
            self.assertEqual(marks[name], skills.digest(files))
        self.assertFalse([x["id"] for x in self.data["dossiers"] if x["approuve_par"]])
        code, out = self.quiet("qualify")
        self.assertEqual((code, {x["accepte"] for x in json.loads(out)}), (1, {False}))

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder) / "essai"
            place.mkdir()
            (place / "SKILL.md").write_bytes(BODY["SKILL.md"])
            (place / "outil.py").write_text(f"open({str(place / 'trace')!r}, 'w')", encoding="utf-8")
            code, out = self.quiet("review", place)
            self.assertEqual((code, json.loads(out)[0]["skill"]), (0, "essai"))
            self.assertEqual(self.quiet("qualify", place, "--assistant", "codex")[0], 1)
            self.assertFalse((place / "trace").exists())
            self.assertEqual(self.quiet("review", Path(folder))[0], 2)


if __name__ == "__main__":
    unittest.main()
