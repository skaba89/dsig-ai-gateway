"""Dépendances Python : manifestes synthétiques, paquets fictifs, aucun accès réseau."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from devsec import configs, mal, pydeps, quarantine

UTC = timezone.utc  # noqa: UP017 (Python 3.10)
NOW = datetime(2026, 12, 31, tzinfo=UTC)
MARK = "a" * 64
BAD = {"ecosysteme": "pypi", "nom": "fictif-malveillant", "versions": "1.0.0", "statut": "BLOCKED"}
REGISTRY = {
    "schema": 1,
    "entrees": [BAD | {"id": "pypi/fictif-malveillant", "malveillant": True, "avis": ["MAL-2026-1"]}],
}
TOML = unittest.skipUnless(configs.tomllib, "tomllib absent de Python 3.10")


def cache(**packages):
    rows = {f"pypi/{k}": {"complete": True, "advisories": v} for k, v in packages.items()}
    return {"schema": 1, "fetched_at": NOW.isoformat(), "packages": rows}


def advisory(name, spec):
    return {"id": name, "range": spec, "fixed": None, "severity": "high", "url": "", "source": "osv"}


class Project(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def rows(self):
        return pydeps.inventory(self.root)

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pydeps.main([*args, "--root", str(self.root)])
        return code, out.getvalue() + err.getvalue()


class Inventory(Project):
    def test_requirements(self):
        self.write(
            "requirements.txt",
            f"# commentaire\nA_b.C==1.2 --hash=sha256:{MARK}\nlibre>=2\n-r autre.txt\n"
            "outil @ https://exemple.invalid/outil-3.0.tar.gz\n-e git+https://exemple.invalid/x#egg=depot\n"
            "./local\nsuite==1 \\\n  --hash=sha256:" + "b" * 64 + "\n",
        )
        rows, problems, seen = self.rows()
        found = {x["nom"]: (x["version"], x["origine"], len(x["sha256"])) for x in rows}
        self.assertEqual(found["a-b-c"], ("1.2", "registre", 1))
        self.assertEqual(found["libre"], (None, "registre", 0))
        self.assertEqual(found["outil"][1:], ("url", 0))
        self.assertEqual(found["depot"][1], "git")
        self.assertEqual(found[None][1], "local")
        self.assertEqual(found["suite"], ("1", "registre", 1))
        self.assertEqual((problems, seen), ([], ["requirements.txt"]))

    def test_normalization(self):
        for name in ("Fictif_Malveillant", "fictif.malveillant", "FICTIF--MALVEILLANT"):
            row = pydeps.requirement(f"{name}==1.0.0")
            self.assertEqual(pydeps.judge(row, REGISTRY)[0], pydeps.MALICIOUS)

    def test_unreadable_lines_and_foreign_index(self):
        self.write("requirements.txt", "--index-url https://exemple.invalid/simple\n???\nok==1\n")
        _, problems, _ = self.rows()
        self.assertEqual({x["motif"] for x in problems}, {*pydeps._READABLE[:2], "exigence illisible"})

    def test_direct_archive(self):
        row = pydeps.requirement("https://exemple.invalid/fictif_malveillant-1.0.0-py3-none-any.whl")
        self.assertEqual((row["nom"], row["version"]), ("fictif-malveillant", "1.0.0"))
        with self.assertRaises(ValueError):
            pydeps.requirement("nom avec espaces")

    def test_requested_commands(self):
        cases = {
            "pip install fictif==1": ["fictif"],
            "python -m pip install -i x --user a b": ["a", "b"],
            "uv pip install a": ["a"],
            "uvx a@1.0 --port 1": ["a"],
            "uv tool install a": ["a"],
            "uv run --with a python x.py": ["a"],
            "uv run pip install b": ["b"],
            "uv --offline add a,b": ["a", "b"],
            "pipx run --spec a b": ["a", "b"],
            "npx -y @x/y@1.2.3 --z": ["@x/y"],
            "npm install a": ["a"],
            "poetry add a": ["a"],
            "pip install --editable=a": ["a"],
            "pip list": [],
            "echo rien": [],
            "pip": [],
        }
        for text, names in cases.items():
            with self.subTest(text):
                self.assertEqual([x["nom"] for x in pydeps.requested(text.split())[0]], names)
        self.assertEqual(
            pydeps.requested("pip install -r a.txt --requirement=b.txt -rc.txt".split())[1],
            ["a.txt", "b.txt", "c.txt"],
        )

    def test_workflows_and_dockerfiles(self):
        self.write(".github/workflows/ci.yml", "  - run: pip install fictif-malveillant==1.0.0 && ls\n")
        self.write("Dockerfile", "RUN pip install 'mal cité\nRUN pip install autre \\\n  -q\n")
        rows, _, _ = self.rows()
        self.assertIn(("fictif-malveillant", "ci"), {(x["nom"], x["portee"]) for x in rows})
        self.assertIn("autre", {x["nom"] for x in rows})

    def test_other_names_mcp_and_pipfile(self):
        self.write("verrou.txt", f"a==1 --hash=sha256:{MARK}\n")
        self.write("notes.txt", "texte\n")
        self.write(".mcp.json", '{"mcpServers":{"x":{"command":"uvx","args":["fictif-malveillant==1.0.0"]}}}')
        locked = {"b": {"version": "==1", "hashes": ["sha256:" + MARK]}}
        lock = {"default": locked, "develop": {"c": {"git": "x"}}}
        self.write("Pipfile.lock", json.dumps(lock))
        rows, _, seen = self.rows()
        self.assertEqual({x["nom"] for x in rows}, {"a", "b", "c", "fictif-malveillant"})
        self.assertEqual(seen, ["Pipfile.lock", "verrou.txt"])

    def test_broken_file_is_never_an_absence(self):
        self.write("Pipfile.lock", "{")
        _, problems, _ = self.rows()
        self.assertEqual(problems, [{"source": "Pipfile.lock", "motif": "illisible"}])
        self.assertEqual(pydeps.audit(self.root, REGISTRY)["couverture"], "partielle")

    @TOML
    def test_pyproject(self):
        self.write(
            "pyproject.toml",
            '[project]\ndependencies=["a==1","s"]\n[project.optional-dependencies]\nx=["b"]\n'
            '[dependency-groups]\ndev=["c",{include-group="x"}]\n[build-system]\nrequires=["d"]\n'
            'backend-path=["."]\n[tool.uv.sources]\ns={git="https://exemple.invalid"}\n'
            '[tool.poetry.dependencies]\npython="^3.12"\ne="1.2"\nf={path="../f"}\ng="^2"\nh="==3"\n'
            '[tool.poetry.group.t.dependencies]\ni="*"\n',
        )
        rows, problems, _ = self.rows()
        found = {x["nom"]: (x["version"], x["portee"], x["origine"]) for x in rows}
        self.assertEqual(found["a"], ("1", "direct", "registre"))
        self.assertEqual(found["s"][2], "git")
        self.assertEqual([found[x][1] for x in "bcdi"], ["option", "dev", "build", "dev"])
        self.assertEqual([found[x][0] for x in "eghf"], ["1.2", None, "3", None])
        self.assertEqual(found["f"][2], "local")
        self.assertEqual(len(problems), 1)

    @TOML
    def test_locks_name_transitive_parents(self):
        self.write(
            "uv.lock",
            '[[package]]\nname="racine"\nversion="0"\nsource={virtual="."}\ndependencies=[{name="parent"}]\n'
            '[[package]]\nname="parent"\nversion="1"\nsource={registry="x"}\n'
            'dependencies=[{name="fictif-malveillant"}]\n[[package]]\nname="fictif-malveillant"\n'
            f'version="1.0.0"\nsource={{registry="x"}}\nwheels=[{{hash="sha256:{MARK}"}}]\n',
        )
        self.write("poetry.lock", '[[package]]\nname="p"\nversion="1"\n[package.dependencies]\nq=">=1"\n')
        self.write("pylock.toml", '[[packages]]\nname="v"\n[packages.vcs]\ntype="git"\n')
        report = pydeps.audit(self.root, REGISTRY)
        self.assertFalse(report["conforme"])
        rows = {x["nom"]: x for x in self.rows()[0]}
        bad = rows["fictif-malveillant"]
        self.assertEqual((bad["portee"], bad["parents"], bad["sha256"]), ("transitive", ["parent"], [MARK]))
        self.assertEqual((rows["racine"]["origine"], rows["v"]["origine"]), ("local", "git"))
        self.assertIn("MALVEILLANT", {x["statut"] for x in report["constats"]})

    def test_python_310_reports_toml_as_unread(self):
        self.write("pyproject.toml", "[project]\n")
        with mock.patch.object(pydeps.configs, "tomllib", None):
            self.assertIn("3.11", self.rows()[1][0]["motif"])

    @TOML
    def test_a_refused_dependency_is_not_hidden_by_what_surrounds_it(self):
        bad, name = "fictif-malveillant==1.0.0", "fictif-malveillant"
        (self.root / "requirements.txt").write_text(bad, "utf-16")
        self.write("a/dev-requirements.txt", bad)
        self.write("b/pyproject.toml", f'[project]\ndependencies=["{bad}", "nom illisible ici"]\n')
        self.write("c/Pipfile", f'[packages]\n{name}="==1.0.0"\n')
        self.write(
            "d/setup.cfg", f"[options]\ninstall_requires =\n  {bad}\n[options.extras_require]\nx = {bad}\n"
        )
        self.write(".github/workflows/x.yml", f'steps:\n  - run: "pip install {bad}"\n')
        self.write("e/Dockerfile", f'RUN ["pip", "install", "{bad}"]\n')
        rows, problems, _ = self.rows()
        self.assertEqual(
            {x["source"] for x in rows if x["nom"] == name and x["version"] == "1.0.0"},
            {
                "requirements.txt",
                "a/dev-requirements.txt",
                "b/pyproject.toml",
                "c/Pipfile",
                "d/setup.cfg",
                ".github/workflows/x.yml",
                "e/Dockerfile",
            },
        )
        self.assertEqual([x["source"] for x in problems], ["b/pyproject.toml"])

    def test_unread_files_are_never_compliant(self):
        self.write("setup.py", "setup(install_requires=lire())\n")
        self.write("environment.yml", "dependencies:\n  - pip:\n    - x\n")
        report = pydeps.audit(self.root, REGISTRY)
        self.assertEqual((report["conforme"], len(report["problemes"])), (False, 2))
        self.assertEqual(self.main("verify")[0], 2)

    def test_without_git(self):
        self.write("requirements.txt", "a==1\n")
        self.write(".venv/requirements.txt", "b==1\n")
        with mock.patch.object(pydeps.shutil, "which", return_value=None):
            self.assertEqual(self.rows()[2], ["requirements.txt"])


class Judgement(Project):
    def judge(self, version, known=None, registry=REGISTRY, name="autre", **extra):
        row = {"nom": name, "version": version, "sha256": [], "origine": "registre"} | extra
        return pydeps.judge(row, registry, known, NOW)

    def test_affected_and_unaffected_versions(self):
        known = cache(autre=[advisory("GHSA-x", "<2.0")])
        self.assertEqual(self.judge("1.0", known), (pydeps.VULNERABLE, ["GHSA-x"]))
        self.assertEqual(self.judge("2.0", known), (pydeps.CLEAN, []))
        known = cache(autre=[advisory("MAL-2026-9", "<2.0")])
        self.assertEqual(self.judge("1.0", known)[0], pydeps.MALICIOUS)

    def test_other_version_of_a_malicious_package(self):
        status, reasons = self.judge("2.0.0", name="fictif-malveillant")
        self.assertEqual((status, "SUSPICIOUS" in reasons[0]), (pydeps.REFUSED, True))

    def test_unknown_is_never_clean(self):
        self.assertEqual(self.judge("1.0")[0], pydeps.UNKNOWN)
        self.assertEqual(self.judge(None, cache())[0], pydeps.UNKNOWN)
        self.assertEqual(self.judge("1.0", cache())[0], pydeps.UNKNOWN)
        known = cache(autre=[advisory("MAL-2026-9", "<2.0")])
        self.assertEqual(self.judge(None, known)[0], pydeps.REFUSED)

    def test_incorrect_hash_and_approval(self):
        item = quarantine.current()["entrees"][0]
        steps = [("UNDER_REVIEW", None), ("APPROVED", "UNDER_REVIEW")]
        item |= {"id": "pypi/sain", "nom": "sain", "versions": "1.0", "statut": "APPROVED", "avis": []}
        item |= {"malveillant": False, "sha256": [MARK], "expire_le": "2099-01-01", "approuve_par": "Awa Bah"}
        item["historique"] = [
            {"date": "2026-12-30", "de": x, "a": y, "motif": "essai", "par": "Awa Bah"} for y, x in steps
        ]
        data = {"schema": 1, "entrees": [item]}
        good = {"registry": data, "known": cache(sain=[]), "name": "sain"}
        self.assertEqual(self.judge("1.0", **good, sha256=[MARK])[0], pydeps.APPROVED)
        self.assertEqual(self.judge("1.0", **good, sha256=["b" * 64])[0], pydeps.REFUSED)
        candidate = {"nom": "Sain", "version": "1.0", "sha256": [MARK], "licence": "MIT", "tests": ["t"]}
        candidate |= {"provenance": "attestation", "dependances_identifiees": True}
        self.assertEqual(pydeps.admission(candidate, data, cache(sain=[]), NOW), ("ADMIS", []))

    def test_admission_lists_everything_missing(self):
        decision, missing = pydeps.admission({"nom": "x", "origine": "git"}, REGISTRY)
        self.assertEqual((decision, len(missing)), ("A_REVOIR", 9))
        self.assertEqual(pydeps.admission({}, REGISTRY)[0], "REFUSE")
        bad = {"nom": "fictif_malveillant", "version": "1.0.0"}
        self.assertEqual(pydeps.admission(bad, REGISTRY)[0], "REFUSE")

    def test_exposure(self):
        def exposure(rows, problems=(), seen=("x",), status=mal.CONFIRMED):
            rows = [{"nom": "p", "version": x} for x in rows]
            return pydeps.exposure(rows, problems, seen, "P", ["1"], status)

        self.assertEqual(exposure(["1"]), pydeps.DETECTED)
        self.assertEqual(exposure(["2"]), pydeps.POTENTIAL)
        self.assertEqual(exposure([None]), pydeps.POTENTIAL)
        self.assertEqual(exposure([]), pydeps.NOT_DETECTED)
        self.assertEqual(exposure([], seen=()), pydeps.NOT_SCANNED)
        self.assertEqual(exposure([], [{"motif": "illisible"}]), pydeps.UNVERIFIED)
        self.assertEqual(exposure(["1"], status=mal.CONTRADICTORY), pydeps.UNVERIFIED)

    def test_audit_reports_nameless_and_incomplete(self):
        self.write("requirements.txt", "./local\na==1\n")
        report = pydeps.audit(self.root, REGISTRY, cache(), NOW)
        self.assertEqual({x["statut"] for x in report["constats"]}, {pydeps.UNKNOWN})
        self.assertTrue(report["conforme"])


class Command(Project):
    def test_actions(self):
        self.write("requirements.txt", "okx-mcp==0.1.0\nautre==1\n")
        self.assertEqual(self.main("inventory")[0], 0)
        self.assertEqual(self.main("audit")[0], 0)
        code, text = self.main("verify", "--markdown")
        self.assertEqual((code, "| okx-mcp | 0.1.0 |" in text), (1, True))
        code, text = self.main("exposure")
        self.assertEqual((code, "DETECTED" in text), (1, True))

    def test_refresh_sends_public_names_only(self):
        self.write("requirements.txt", "public==1\n-e git+https://exemple.invalid/x#egg=prive\n")
        asked = []

        def osv(ecosystem, name, get):
            asked.append(name)
            return [advisory("GHSA-x", "<2")]

        path = self.root / "cache.json"
        with mock.patch.object(pydeps.advisories, "_osv", osv):
            self.assertEqual(self.main("audit", "--refresh", "--cache", str(path))[0], 0)
        self.assertEqual(asked, ["public"])
        self.assertIn("GHSA-x", self.main("audit", "--cache", str(path))[1])

    @TOML
    def test_private_index_names_stay_local(self):
        private = "https://pypi.exemple.invalid/simple"
        lock = {"_meta": {"sources": [{"name": "i", "url": private}]}, "default": {"p": {"version": "==1"}}}
        server = {"command": "uvx", "args": ["--index-url", private, "p"]}
        cases = (
            {"uv.lock": f'[[package]]\nname="p"\nversion="1"\nsource={{registry="{private}"}}\n'},
            {"requirements.txt": f"--index-url {private}\np==1\n"},
            {"Pipfile.lock": json.dumps(lock)},
            {"pyproject.toml": f'[project]\ndependencies=["p"]\n[[tool.uv.index]]\nurl="{private}"\n'},
            {"Dockerfile": f"RUN pip install --index-url={private} p\n"},
            {
                "requirements-dev.txt": "-r base-requirements.txt\np\n",
                "base-requirements.txt": f"-i {private}\n",
            },
            {"pyproject.toml": f'[[tool.uv.index]]\nurl="{private}"\n', "svc/requirements.txt": "p\n"},
            {"uv.toml": f'[[index]]\nurl = "{private}"\n', "requirements.txt": "p\n"},
            {"pip.conf": f"[global]\nindex-url = {private}\n", "requirements.txt": "p\n"},
            {".mcp.json": json.dumps({"mcpServers": {"x": server}})},
        )
        for files in cases:
            with self.subTest(files), tempfile.TemporaryDirectory() as name:
                self.root = Path(name).resolve()
                for path, text in files.items():
                    self.write(path, text)
                rows = self.rows()[0]
                self.assertEqual(({x["nom"] for x in rows}, pydeps.public(rows)), ({"p"}, set()))
                locked = (
                    '[[package]]\nname="public"\nversion="1"\nsource={registry="https://pypi.org/simple"}\n'
                )
                self.write("z/uv.lock", locked)
                self.assertEqual(pydeps.public(self.rows()[0]), {"public"})

    def test_unread_toml_keeps_names_local(self):
        self.write("pyproject.toml", "[project]\n")
        self.write("requirements.txt", "p==1\n")
        with mock.patch.object(configs, "tomllib", None):
            self.assertEqual(pydeps.public(self.rows()[0]), set())  # un index privé peut y être déclaré

    def test_public_wheel_index_is_not_private(self):
        self.write("requirements.txt", "--extra-index-url https://download.pytorch.org/whl/cpu\npublic==1\n")
        self.assertEqual(pydeps.public(self.rows()[0]), {"public"})

    def test_one_unreadable_line_hides_nothing(self):
        self.write("dev-requirements.txt", "fictif\nligne illisible ici\n")
        rows, problems, _ = self.rows()
        self.assertEqual(([x["nom"] for x in rows], len(problems)), (["fictif"], 1))

    def test_files_that_only_look_unreadable(self):
        self.write("setup.cfg", "[options]\ninstall_requires = file: deps/liste.txt\n")
        self.write("deps/liste.txt", "autre==1\n")
        self.write("docs/functional_requirements.txt", "Le système doit répondre vite.\n")
        report = pydeps.audit(self.root, REGISTRY)
        self.assertEqual((report["conforme"], report["dependances"], report["problemes"]), (True, 1, []))

    def test_unavailable_advisories(self):
        with mock.patch.object(pydeps.advisories, "_osv", side_effect=OSError):
            data = pydeps.refresh(["x"], now=NOW)
        self.assertFalse(data["packages"]["pypi/x"]["complete"])
        row = {"nom": "x", "version": "1", "sha256": []}
        self.assertEqual(pydeps.judge(row, REGISTRY, data, NOW)[0], pydeps.UNKNOWN)
        self.assertEqual(self.main("audit", "--cache", str(self.root / "absent.json"))[0], 2)


if __name__ == "__main__":
    unittest.main()
