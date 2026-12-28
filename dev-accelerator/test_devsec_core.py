"""Contrats partagés : versions et découverte des configurations."""

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from devsec import configs, versions
from devsec.versions import InvalidVersion, compare, in_range, is_prerelease


class Versions(unittest.TestCase):
    def ordered(self, items, scheme="pep440"):
        for i, one in enumerate(items):
            for j, two in enumerate(items):
                with self.subTest(one=one, two=two):
                    self.assertEqual(compare(one, two, scheme), (i > j) - (i < j))

    def test_pep440_order(self):
        self.ordered(
            [
                "1.0.dev1",
                "1.0a1.dev1",
                "1.0a1",
                "1.0b2",
                "1.0rc1",
                "1.0",
                "1.0+local.1",
                "1.0.post1.dev2",
                "1.0.post1",
                "1.0.1",
                "1.10",
                "2.0",
                "1!0.1",
            ]
        )
        for one, two in (
            ("1.0", "1"),
            ("v1.0-1", "1.0.post1"),
            ("1.0-alpha", "1.0a0"),
            ("1.0_rc.2", "1.0c2"),
        ):
            self.assertEqual(compare(one, two), 0)

    def test_calendar_order_is_numeric(self):
        self.ordered(
            ["2025.12.18", "2026.6.4", "2026.11.4", "2026.11.27", "2026.12.5", "2026.12.18", "2026.12.25"]
        )
        self.assertGreater("2026.6.4", "2026.12.25")  # une comparaison de chaînes se tromperait
        self.assertEqual(versions.calendar("2026.12.25"), date(2026, 12, 25))
        self.assertIsNone(versions.calendar("2026.13.40"))
        self.assertIsNone(versions.calendar("1.2.3"))

    def test_semver_order(self):
        self.ordered(
            [
                "1.0.0-alpha",
                "1.0.0-alpha.1",
                "1.0.0-alpha.beta",
                "1.0.0-beta",
                "1.0.0-beta.2",
                "1.0.0-beta.11",
                "1.0.0-rc.1",
                "1.0.0",
                "1.0.10",
                "2.0.0",
            ],
            "semver",
        )
        self.assertEqual(compare("1.0.0+a", "1.0.0+b", "semver"), 0)

    def test_prereleases(self):
        for text in ("1.0a1", "1.0.dev1", "2026.12.25rc1", "1.0.post1.dev1"):
            self.assertTrue(is_prerelease(text))
        self.assertFalse(is_prerelease("1.0.post1"))
        self.assertTrue(is_prerelease("1.0.0-rc.1", "semver"))
        self.assertFalse(is_prerelease("1.0.0", "semver"))

    def test_ranges(self):
        for version, spec, expected in (
            ("2026.12.18", "<= 2026.12.18", True),
            ("2026.12.25", "<= 2026.12.18", False),
            ("2026.12.18.post1", "<= 2026.12.18", False),
            ("2026.11.4", ">= 2026.11.4, < 2026.12.18", True),
            ("2026.11.27", "2026.11.27", True),
            ("3.12", ">=3.11,!=3.12.*", False),
            ("3.12.4", "==3.12.*", True),
            ("1.4.5", "~=1.4.2", True),
            ("1.5.0", "~=1.4.2", False),
            ("1.0", "<1 || >=1.0", True),
            ("1.0", "", True),
        ):
            with self.subTest(version=version, spec=spec):
                self.assertEqual(in_range(version, spec), expected)
        self.assertTrue(in_range("1.2.3", ">=1.0.0, <2.0.0", "semver"))

    def test_unreadable_is_never_safe(self):
        for call in (
            lambda: compare("latest", "1"),
            lambda: compare("1.0", "1.0.0", "semver"),
            lambda: in_range("1", ">= 1, n/a"),
            lambda: in_range("1", ">=1.*"),
            lambda: in_range("1", "~=1"),
            lambda: in_range("latest", ""),
            lambda: compare("1", "1", "autre"),
            lambda: in_range("9", "< 1 || ???"),
        ):
            with self.assertRaises(InvalidVersion):
                call()


class Packages(unittest.TestCase):
    def test_commands(self):
        for command, args, expected in (
            ("uvx", ["mcp-server-git"], ("pypi", "mcp-server-git", None)),
            (
                "uvx",
                ["--python", "3.12", "mcp_server_git==2026.12.18"],
                ("pypi", "mcp-server-git", "2026.12.18"),
            ),
            ("uvx", ["--from", "mcp-server-git@2026.12.25", "x"], ("pypi", "mcp-server-git", "2026.12.25")),
            ("uvx", ["--from=mcp-server-git[a]==1", "x"], ("pypi", "mcp-server-git", "1")),
            ("uv", ["tool", "run", "mcp-server-git"], ("pypi", "mcp-server-git", None)),
            (r"C:\Outils\uvx.exe", ["mcp-server-git"], ("pypi", "mcp-server-git", None)),
            ("cmd", ["/c", "npx", "-y", "@org/srv@1.2.3"], ("npm", "@org/srv", "1.2.3")),
            ("/usr/bin/npx", ["srv"], ("npm", "srv", None)),
            ("npx", ["-y"], ("npm", None, None)),
            ("pipx", ["run", "a-b==2"], ("pypi", "a-b", "2")),
            ("python3.12", ["-m", "mcp_server_git"], ("pypi", "mcp-server-git", None)),
            ("python", ["serveur.py"], (None, None, None)),
            ("docker", ["run", "-i", "--rm", "ghcr.io/org/srv:1.0"], ("docker", "ghcr.io/org/srv", "1.0")),
            ("docker", ["run", "mcp/git"], ("docker", "mcp/git", None)),
            ("docker", ["run", "mcp/git@sha256:ab"], ("docker", "mcp/git", "sha256:ab")),
            ("docker", ["run"], (None, None, None)),
            ("uvx", ["./local"], ("pypi", None, None)),
            ("mcp-server-git", [], ("pypi", "mcp-server-git", None)),
            ("autre", [], (None, None, None)),
        ):
            with self.subTest(command=command, args=args):
                self.assertEqual(configs.package_of(command, args), expected)


class Discovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.home = (
            Path(folder.name).resolve() / "Projet été",
            Path(folder.name).resolve() / "home",
        )
        self.root.mkdir()
        self.home.mkdir()

    def put(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def test_three_assistants_and_no_value(self):
        secret = "Zq7" + "abc123DEF456" * 2
        git = {"command": "uvx", "args": ["mcp-server-git==2026.12.18"], "env": {"JETON": secret}}
        self.put(self.root / ".mcp.json", {"mcpServers": {"git": git, "vide": {}}})
        self.put(
            self.home / ".claude.json",
            {
                "mcpServers": {"u": git},
                "projects": {
                    str(self.root): {"mcpServers": {"l": {"url": f"https://{secret}@h.example/sse"}}},
                    "/autre": {"mcpServers": {"x": {}}},
                },
            },
        )
        self.put(
            self.root / ".cursor/mcp.json",
            {
                "mcpServers": {
                    "h": {"url": "http://127.0.0.1:3001/mcp"},
                    "c": {"command": ["npx", "srv@1.0.0"]},
                    "bad": {"url": "http://[mauvais"},
                }
            },
        )
        servers, problems = configs.discover(self.root, self.home)
        self.assertEqual(problems, [])
        found = {(x.agent, x.scope, x.name): x for x in servers}
        self.assertEqual(found["claude", "projet", "git"].version, "2026.12.18")
        self.assertEqual(found["claude", "projet", "vide"].transport, "inconnu")
        self.assertEqual(found["claude", "local", "l"].transport, "sse")
        self.assertTrue(found["cursor", "projet", "h"].loopback)
        self.assertEqual(found["cursor", "projet", "c"].package, "srv")
        self.assertNotIn(("claude", "local", "x"), found)
        text = json.dumps([x.public() for x in servers]) + repr(servers)
        self.assertNotIn(secret, text)
        self.assertIn("JETON", text)
        self.assertEqual({x.scope for x in configs.discover(self.root, self.home, True)[0]}, {"projet"})

    def test_codex(self):
        self.put(
            self.root / ".codex/config.toml",
            '[mcp_servers.git]\ncommand = "uvx"\nargs = ["mcp-server-git"]\n',
        )
        servers, problems = configs.discover(self.root, self.home)
        if configs.tomllib:
            self.assertEqual([(x.agent, x.package) for x in servers], [("codex", "mcp-server-git")])
        with mock.patch.object(configs, "tomllib", None):  # Python 3.10
            servers, problems = configs.discover(self.root, self.home)
        self.assertEqual((servers, len(problems)), ([], 1))

    def test_unreadable_is_reported(self):
        self.put(self.root / ".mcp.json", "{")
        self.put(self.root / ".cursor/mcp.json", [])
        self.assertEqual(len(configs.discover(self.root, self.home)[1]), 2)

    def test_documented_locations(self):
        with (
            mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home / "cx")}),
            mock.patch.object(Path, "home", return_value=self.home),
        ):
            paths = [str(x[2]) for x in configs.locations(self.root, self.home)]
        self.assertIn(str(self.home / "cx" / "config.toml"), paths)


if __name__ == "__main__":
    unittest.main()
