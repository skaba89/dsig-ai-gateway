"""Porte MCP : registres, avis et dépôts synthétiques. Aucun accès réseau."""

import contextlib
import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from devsec import advisories, mcpgate
from devsec.advisories import CLEAN, UNKNOWN, VULNERABLE, assess, refresh

UTC = timezone.utc  # noqa: UP017 (datetime.UTC n'existe qu'à partir de Python 3.11)

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
TODAY = NOW.date()
READ = ["git_status", "git_log"]
SHA = "a" * 64
ENTRY = {
    "name": "git",
    "ecosystem": "pypi",
    "package": "mcp-server-git",
    "publisher": "x",
    "class": "officiel",
    "repository": "https://github.com/modelcontextprotocol/servers",
    "license": "MIT",
    "status": "APPROVED",
    "cost": "aucun",
    "transports": ["stdio"],
    "permissions": {"tools": READ},
    "forbidden": "<= 2026.12.18",
    "approved_versions": [
        {"version": "2026.12.25", "sha256": [SHA], "qualified_at": "2026-12-28", "approved_by": "Awa Bah"}
    ],
}
GHSA = {
    "id": "GHSA-wmqp-mjqx-wrvr",
    "severity": "high",
    "source": "éditeur",
    "range": "<= 2026.12.18",
    "url": "u",
}


def register(**changes):
    return {"schema": 1, "components": [copy.deepcopy(ENTRY) | changes], "exceptions": []}


def cache(advisory=GHSA, complete=True, age=0):
    return {
        "schema": 1,
        "fetched_at": (NOW - timedelta(days=age)).isoformat(),
        "packages": {
            "pypi/mcp-server-git": {"complete": complete, "advisories": [advisory] if advisory else []}
        },
    }


def component(**changes):
    return {
        "ecosystem": "pypi",
        "package": "mcp-server-git",
        "version": "2026.12.25",
        "transport": "stdio",
        "tools": READ,
    } | changes


class Assess(unittest.TestCase):
    def test_each_package_keeps_its_own_ranges(self):
        def span(name, fixed):
            events = [{"introduced": "2.0.0"}, {"fixed": fixed}]
            return {"package": {"name": name}, "ranges": [{"type": "SEMVER", "events": events}]}

        shared = {"id": "GHSA-x", "affected": [span("@m/hono", "2.0.1"), span("@m/server", "2.1.0")]}
        rows = list(advisories._osv("npm", "@m/hono", lambda *_: ({"vulns": [shared]}, None)))
        self.assertEqual([x["range"] for x in rows], [">= 2.0.0, < 2.0.1"])

    def status(self, version, data):
        return assess(data, "pypi", "mcp-server-git", version, NOW)[0]

    def test_status(self):
        self.assertEqual(self.status("2026.12.18", cache()), VULNERABLE)
        self.assertEqual(self.status("2026.6.4", cache()), VULNERABLE)
        self.assertEqual(self.status("2026.12.25", cache()), CLEAN)
        self.assertEqual(self.status("2026.12.18", cache(age=90)), VULNERABLE)  # un avis connu ne périme pas
        for data in (
            None,
            cache(age=8),
            cache(age=-1),
            cache(complete=False),
            {"packages": {}},
            cache(GHSA | {"range": "toutes ?"}),
        ):
            self.assertEqual(self.status("2026.12.25", data), UNKNOWN)

    def test_load(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "c.json"
            self.assertIsNone(advisories.load(path))
            for text, good in (
                ("{", False),
                ("[]", False),
                ('{"schema":1,"fetched_at":"x","packages":{}}', False),
                (json.dumps(cache()), True),
            ):
                path.write_text(text)
                self.assertEqual(advisories.load(path) is not None, good)


class Refresh(unittest.TestCase):
    def test_sources_are_merged_and_nothing_private_is_sent(self):
        sent = []
        osv = [
            {
                "vulns": [
                    {
                        "id": "A",
                        "affected": [
                            {
                                "ranges": [
                                    {"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2"}]}
                                ]
                            }
                        ],
                        "database_specific": {"severity": "MODERATE"},
                    },
                    {
                        "id": "B",
                        "affected": [
                            {
                                "versions": ["7"],
                                "ranges": [
                                    {"type": "GIT", "events": []},
                                    {
                                        "type": "ECOSYSTEM",
                                        "events": [
                                            {"introduced": "3"},
                                            {"last_affected": "4"},
                                            {"introduced": "5"},
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "id": "C",
                        "affected": [{"ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}]}]}],
                    },
                    {"id": "D", "withdrawn": "x"},
                ],
                "next_page_token": "p",
            },
            {},
        ]
        pages = [
            (
                [
                    {
                        "ghsa_id": "E",
                        "severity": "critical",
                        "html_url": "u",
                        "vulnerabilities": [
                            {
                                "package": {"ecosystem": "pip", "name": "mcp-server-git"},
                                "vulnerable_version_range": "<= 9",
                            },
                            {"package": {"ecosystem": "npm", "name": "autre"}},
                        ],
                    }
                ],
                "suite",
            ),
            ([{"ghsa_id": "F", "withdrawn_at": "x"}], None),
        ]

        def get(url, body=None):
            sent.append((url, copy.deepcopy(body)))
            return (osv.pop(0), None) if body else pages.pop(0)

        data = refresh([ENTRY, ENTRY | {"class": "interne"}, ENTRY | {"ecosystem": "docker"}], get, NOW)
        entry = data["packages"]["pypi/mcp-server-git"]
        self.assertTrue(entry["complete"])
        found = {x["id"]: (x["severity"], x["range"]) for x in entry["advisories"]}
        self.assertEqual(
            found,
            {
                "A": ("medium", "< 2"),
                "B": ("high", "7 || >= 3, <= 4 || >= 5"),
                "C": ("high", ""),
                "E": ("critical", "<= 9"),
            },
        )
        self.assertNotIn("2026.12.25", json.dumps(sent))  # la version installée n'est pas transmise

    def test_failure_is_unknown(self):
        def broken(url, body=None):
            raise urllib.error.URLError("hors ligne")

        for item in (ENTRY, ENTRY | {"repository": "https://exemple.invalid/x"}):
            data = refresh([item], broken if item is ENTRY else lambda u, b=None: ({}, None), NOW)
            self.assertEqual(assess(data, "pypi", "mcp-server-git", "2026.12.25", NOW), (UNKNOWN, []))

    def test_fetch_is_bounded(self):
        for url in (
            "http://api.osv.dev/v1/query",
            "https://api.github.com.exemple.invalid/",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError):
                advisories.fetch(url)
        self.assertIsNone(advisories._NoRedirect().redirect_request())
        answer = mock.MagicMock()
        answer.__enter__.return_value = answer
        answer.headers = {"Link": '<https://api.github.com/x?page=2>; rel="next"'}
        answer.read.return_value = b"[]"
        with (
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "factice"}),
            mock.patch("urllib.request.OpenerDirector.open", return_value=answer) as opened,
        ):
            self.assertEqual(
                advisories.fetch("https://api.github.com/x"), ([], "https://api.github.com/x?page=2")
            )
            self.assertIn("Authorization", opened.call_args[0][0].headers)
            advisories.fetch(advisories.OSV, {"a": 1})
            self.assertNotIn("Authorization", opened.call_args[0][0].headers)


class Rules(unittest.TestCase):
    def rules(self, item, entry=None, data=None):
        return [x[0] for x in mcpgate.check(item, entry or register(), data or cache(), TODAY, NOW)]

    def test_each_rule(self):
        self.assertEqual(self.rules(component()), [])
        self.assertEqual(self.rules(component(hashes=[SHA])), [])
        for item, expected in (
            (component(package="inconnu"), ["non-approuve"]),
            (component(package=None), ["non-approuve"]),
            (component(version=None), ["version-absente"]),
            (component(version="latest"), ["version-absente"]),
            (component(version="2026.12.18"), ["version-interdite", "version-non-qualifiee", "vulnerable"]),
            (component(version="2027.1.2"), ["version-non-qualifiee"]),
            (component(version="2026.12.25rc1"), ["preversion", "version-non-qualifiee"]),
            (component(hashes=["b" * 64]), ["empreinte"]),
            (component(transport="http"), ["permission-non-autorisee"]),
            (component(tools=None), ["permission-non-autorisee"]),
            (component(tools=["git_commit"]), ["permission-non-autorisee"]),
        ):
            with self.subTest(item):
                self.assertEqual(self.rules(item), expected)
        self.assertEqual(self.rules(component(), register(status="UNDER_REVIEW")), ["non-approuve"])
        self.assertEqual(self.rules(component(), data=cache(age=30)), ["avis-inconnus"])
        self.assertEqual(self.rules(component(), register(**{"class": "interne"}), {"packages": {}}), [])
        critical = cache(GHSA | {"severity": "critical", "range": ""})
        self.assertEqual(self.rules(component(), data=critical), ["vulnerable-critique"])

    def test_register_validation(self):
        self.assertEqual(mcpgate.validate(register(), TODAY), [])
        for bad in ([], {}, {"schema": 1, "components": {}, "exceptions": []}):
            self.assertEqual(mcpgate.validate(bad, TODAY), ["structure"])
        good = ENTRY["approved_versions"][0]
        for change in (
            {"license": ""},
            {"class": "autre"},
            {"status": "OK"},
            {"transports": None},
            {"permissions": None},
            {"repository": "inconnu"},
            {"approved_versions": None},
            {"approved_versions": []},
            {"name": ""},
            {"approved_versions": [good | {"version": "latest"}]},
            {"approved_versions": [good | {"sha256": []}]},
            {"approved_versions": [good | {"sha256": ["x"]}]},
            {"approved_versions": [good | {"approved_by": " "}]},
            {"approved_versions": [good | {"approved_by": "claude"}]},
            {"approved_versions": [good | {"approved_by": "DSIG"}]},
            {"approved_versions": [good | {"qualified_at": "2027-01-01"}]},
            {"approved_versions": [{}]},
        ):
            with self.subTest(change):
                self.assertTrue(mcpgate.validate(register(**change), TODAY))
        twice = register()
        twice["components"] *= 2
        self.assertTrue(mcpgate.validate(twice, TODAY))

    def test_exceptions(self):
        good = {
            "package": "mcp-server-git",
            "version": "2026.12.18",
            "rule": "vulnerable",
            "approved_by": "Awa Bah",
            "reason": "Référence isolée du laboratoire GHSA",
            "created": "2026-12-20",
            "expires": "2027-01-10",
        }
        self.assertEqual(mcpgate.exceptions({"exceptions": [good]}, TODAY), ([good], []))
        self.assertEqual(
            mcpgate.exceptions({"exceptions": [good | {"expires": "2026-12-27"}]}, TODAY), ([], [])
        )
        for change in (
            {"reason": "court"},
            {"approved_by": ""},
            {"approved_by": "Codex"},
            {"expires": "2027-06-01"},
            {"created": "2027-01-01"},
            {"rule": "registre-invalide"},
            {"version": None},
            {"expires": "x"},
            {"expires": "2026-12-19"},
        ):
            with self.subTest(change):
                self.assertEqual(len(mcpgate.exceptions({"exceptions": [good | change]}, TODAY)[1]), 1)

    def test_published_register_is_valid_and_forbids_the_advisory(self):
        data = json.loads(mcpgate.REGISTER.read_text("utf-8"))
        self.assertEqual(mcpgate.validate(data), [])
        self.assertEqual(mcpgate.exceptions(data)[1], [])
        rules = [
            x[0] for x in mcpgate.check(component(version="2026.12.18"), data, advisories.load(mcpgate.CACHE))
        ]
        self.assertIn("version-interdite", rules)
        self.assertTrue({"vulnerable", "vulnerable-critique"} & set(rules))


class Gate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "dépôt"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        subprocess.run(  # noqa: S603
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
            cwd=self.root,
            check=True,
            capture_output=True,
        )

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        self.git("add", "-A")

    def run_gate(self, reg=None, **options):
        return mcpgate.gate(self.root, reg or register(), cache(), today=TODAY, now=NOW, **options)

    def test_project_configuration(self):
        self.assertEqual(self.run_gate(), {"bloquant": [], "exempte": [], "examines": 0})
        self.put(
            ".mcp.json", {"mcpServers": {"git": {"command": "uvx", "args": ["mcp-server-git==2026.12.18"]}}}
        )
        report = self.run_gate()
        self.assertIn("vulnerable", [x["regle"] for x in report["bloquant"]])
        reg = register()
        reg["exceptions"] = [
            {
                "package": "mcp-server-git",
                "version": "2026.12.18",
                "rule": "vulnerable",
                "approved_by": "Awa Bah",
                "reason": "Référence isolée du laboratoire",
                "created": str(TODAY),
                "expires": str(TODAY),
            }
        ]
        report = self.run_gate(reg)
        self.assertEqual([x["regle"] for x in report["exempte"]], ["vulnerable"])
        self.assertIn("version-interdite", [x["regle"] for x in report["bloquant"]])

    def test_unreadable_configuration_bad_register_and_exception(self):
        self.put(".cursor/mcp.json", "{")
        self.assertEqual(self.run_gate()["bloquant"][0]["regle"], "configuration-illisible")
        self.assertEqual(self.run_gate(register(license=""))["bloquant"][0]["regle"], "registre-invalide")
        reg = register()
        reg["exceptions"] = [{}]
        self.assertEqual(self.run_gate(reg)["bloquant"][0]["regle"], "exception-invalide")

    def test_dependency_files(self):
        self.put(
            "app/requirements-dev.txt",
            "ruff==1\n# note\nmcp-server-git==2026.12.18 \\\n  --hash=sha256:"
            + SHA
            + "\nMCP_Server.Fetch>=1\n",
        )
        self.put(
            "package.json",
            {
                "dependencies": {"@modelcontextprotocol/server-everything": "^1.0.0", "react": "1"},
                "devDependencies": {"mcp-x": "1.2.3"},
            },
        )
        self.put("sous/package.json", "[")
        found = {(x["package"], x["version"]) for x in mcpgate.dependencies(self.root)}
        self.assertEqual(
            found,
            {
                ("mcp-server-git", "2026.12.18"),
                ("mcp-server-fetch", None),
                ("mcp-x", "1.2.3"),
                ("@modelcontextprotocol/server-everything", None),
                (None, None),
            },
        )
        self.assertEqual(self.run_gate()["examines"], 5)
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(list(mcpgate.dependencies(empty)), [])

    def test_sdk_and_locked_packages(self):
        self.put("requirements.txt", "mcp==1.0.0\nfastmcp>=2\n")
        self.put("package.json", {"dependencies": {"@modelcontextprotocol/sdk": "1.30.0"}})
        nested = "node_modules/a/node_modules/@modelcontextprotocol/server"
        packages = {
            "": {"name": "mcp-x", "version": "1.0.0"},
            "node_modules/react": {"version": "19.0.0"},
            "node_modules/alias": {"name": "@modelcontextprotocol/hono", "version": "2.0.1"},
            nested: {"version": "2.0.0"},
        }
        self.put("package-lock.json", {"packages": packages})
        self.put("sous/package-lock.json", "[")
        self.assertEqual(
            {(x["package"], x["version"]) for x in mcpgate.dependencies(self.root)},
            {
                ("mcp", "1.0.0"),
                ("fastmcp", None),
                ("@modelcontextprotocol/sdk", "1.30.0"),
                ("@modelcontextprotocol/hono", "2.0.1"),
                ("@modelcontextprotocol/server", "2.0.0"),
                (None, None),
            },
        )

    def test_published_register_refuses_the_request_size_advisory(self):
        known, seen = json.loads(mcpgate.REGISTER.read_text("utf-8")), advisories.load(mcpgate.CACHE)
        for package, bad, fixed in (
            ("sdk", "1.30.0", "1.30.1"),
            ("server", "2.0.0", "2.1.0"),
            ("node", "2.0.0", "2.1.0"),
            ("hono", "2.0.0", "2.0.1"),
        ):
            for version, expected in ((bad, True), (fixed, False)):
                item = {"ecosystem": "npm", "package": f"@modelcontextprotocol/{package}", "version": version}
                found = mcpgate.check(item, known, seen, TODAY, NOW)
                with self.subTest(package, version=version):
                    self.assertEqual("version-interdite" in [x for x, _ in found], expected)
                    self.assertEqual("GHSA-f897-62hf-6gxq" in str(found), expected)
                    self.assertIn("non-approuve", [x for x, _ in found])  # corrigé ne veut pas dire approuvé

    def test_permission_drift(self):
        wider = register(permissions={"tools": [*READ, "git_commit"]})
        self.assertEqual(
            [x["regle"] for x in self.run_gate(wider, base=register())["bloquant"]], ["permission-modifiee"]
        )
        wider["components"][0]["approved_versions"][0]["qualified_at"] = "2026-12-27"
        self.assertEqual(self.run_gate(wider, base=register())["bloquant"], [])
        self.assertEqual(self.run_gate(base={"components": []})["bloquant"], [])

    def test_command(self):
        reg, store = self.root / "r.json", self.root / "c.json"
        reg.write_text(json.dumps(register()), encoding="utf-8")
        store.write_text(json.dumps(cache()), encoding="utf-8")
        common = ["--root", str(self.root), "--register", str(reg), "--cache", str(store)]
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(mcpgate.main(["validate", *common]), 0)
            self.assertEqual(mcpgate.main(["check", *common, "--base", "main"]), 0)
            self.assertEqual(mcpgate.main(["check", *common, "--base", "absente"]), 2)
            self.put(".mcp.json", {"mcpServers": {"x": {"command": "npx", "args": ["x"]}}})
            self.assertEqual(mcpgate.main(["check", *common]), 1)
            self.assertEqual(mcpgate.main(["check", *common, "--mode", "audit"]), 0)
            with mock.patch("devsec.advisories.refresh", return_value=cache(complete=False)):
                self.assertEqual(mcpgate.main(["refresh", *common]), 1)
            reg.write_text("{")
            self.assertEqual(mcpgate.main(["check", *common]), 2)

    def test_base_register_is_read_from_git(self):
        path = "dev-accelerator/v48/MCP-SECURITY-REGISTER.json"
        self.put(path, register())
        self.git("commit", "-qm", "x")
        self.assertEqual(mcpgate.base_register(self.root, "HEAD"), register())


class Python310(unittest.TestCase):
    """La CI qualifie Python 3.10 : datetime.UTC (3.11+) y lève ImportError dès l'import du module."""

    def test_no_datetime_utc_alias(self):
        import ast

        here = Path(__file__).resolve().parent
        found = []
        for path in sorted([*here.glob("devsec/*.py"), *here.glob("test_devsec_*.py")]):
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                imported = isinstance(node, ast.ImportFrom) and node.module == "datetime"
                if imported and any(alias.name == "UTC" for alias in node.names):
                    found.append(f"{path.name}:{node.lineno}")
                elif isinstance(node, ast.Attribute) and node.attr == "UTC":
                    if isinstance(node.value, ast.Name) and node.value.id == "datetime":
                        found.append(f"{path.name}:{node.lineno}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
