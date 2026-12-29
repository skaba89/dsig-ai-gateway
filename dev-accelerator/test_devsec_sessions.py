"""Isolation des contextes et audit des transports. Les transports MCP réels sont essayés par mcp_lab.py."""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from devsec import mcp_lab, sessions
from devsec.configs import _server
from devsec.sessions import Owner, Policy, Refused, SessionStore

S = "Zq7" + "fAkE0" * 5
ANNE, BOB = Owner("anne", "kora", "claude"), Owner("bob", "kora", "claude")


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Store(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = SessionStore(ttl=100, idle=10, limit=3, clock=self.clock)

    def test_no_leak_between_users_projects_and_agents(self):
        handle = self.store.open(ANNE)
        self.store.context(handle, ANNE)["note"] = "privé"
        for other in (BOB, Owner("anne", "gsp", "claude"), Owner("anne", "kora", "codex")):
            for action in (self.store.context, self.store.close):
                with self.assertRaises(Refused):
                    action(handle, other)
        second = self.store.open(ANNE)
        self.assertEqual(self.store.context(second, ANNE), {})
        self.assertEqual(self.store.context(handle, ANNE), {"note": "privé"})

    def test_refusals_are_identical(self):
        handle, messages = self.store.open(ANNE), set()
        for bad, owner in (
            ("inconnu", ANNE),
            (handle, BOB),
            ("", ANNE),
            (None, ANNE),
            (handle[:-1], ANNE),
            ([1], ANNE),
        ):
            with self.assertRaises(Refused) as stop:
                self.store.context(bad, owner)
            messages.add(str(stop.exception))
        self.assertEqual(len(messages), 1)
        self.assertNotIn(handle, repr(vars(self.store)))
        self.assertNotIn(handle, messages.pop())

    def test_idle_ttl_close_and_reconnection(self):
        handle = self.store.open(ANNE)
        for _ in range(12):  # active, donc limitée par la durée totale seulement
            self.clock.now += 8
            self.store.context(handle, ANNE)
        self.clock.now += 8
        with self.assertRaises(Refused):
            self.store.context(handle, ANNE)
        idle = self.store.open(ANNE)
        data = self.store.context(idle, ANNE)
        data["x"] = 1
        self.clock.now += 10
        self.assertEqual(len(self.store), 0)
        self.assertEqual(data, {}, "contexte nettoyé")
        again = self.store.open(ANNE)
        self.assertNotIn(again, (idle, handle))
        self.store.close(again, ANNE)
        with self.assertRaises(Refused):
            self.store.close(again, ANNE)

    def test_limits(self):
        for _ in range(3):
            self.store.open(ANNE)
        with self.assertRaises(RuntimeError):
            self.store.open(BOB)
        with self.assertRaises(ValueError):
            SessionStore(ttl=0)
        with self.assertRaises(ValueError):
            Owner("anne", " ", "claude")

    def test_concurrent_sessions(self):
        store = SessionStore(limit=64)

        def work(i):
            owner = Owner(f"u{i}", "p", "a")
            handle = store.open(owner)
            for n in range(50):
                store.context(handle, owner)[n] = i
            return set(store.context(handle, owner).values()) == {i}

        with ThreadPoolExecutor(16) as pool:
            self.assertTrue(all(pool.map(work, range(64))))
        self.assertEqual(len(store), 64)


class Permissions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "kora"
        self.root.mkdir()
        self.store = SessionStore()
        self.handle = self.store.open(ANNE, Policy(frozenset({"lire"}), frozenset({"ecrire"}), (self.root,)))

    def call(self, tool, action=lambda: "ok", **options):
        return self.store.call(self.handle, ANNE, tool, action, **options)

    def test_read_only_by_default(self):
        bare = self.store.open(BOB)
        with self.assertRaises(PermissionError):
            self.store.call(bare, BOB, "lire", lambda: 1)
        self.assertEqual(self.call("lire", path=self.root / "a"), "ok")
        for options in ({}, {"confirmed": "oui"}, {"confirmed": False}):
            with self.assertRaises(PermissionError):
                self.call("ecrire", key="k", **options)
        with self.assertRaises(ValueError):
            self.call("ecrire", confirmed=True)

    def test_paths(self):
        for path in (self.root / "../autre", self.root.parent, "/etc/passwd"):
            with self.assertRaises(PermissionError):
                self.call("lire", path=path)
        try:
            (self.root / "lien").symlink_to(self.root.parent, target_is_directory=True)
        except OSError:
            self.skipTest("lien symbolique indisponible")
        with self.assertRaises(PermissionError):
            self.call("lire", path=self.root / "lien/autre")

    def test_a_write_never_runs_twice(self):
        count, barrier = [], threading.Barrier(8)

        def attempt(_):
            barrier.wait()
            return self.call("ecrire", lambda: count.append(1) or "fait", confirmed=True, key="k1")

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(set(pool.map(attempt, range(8))), {"fait"})
        self.assertEqual(len(count), 1)
        with self.assertRaises(ValueError):
            self.call("ecrire", confirmed=True, key="k1", path=self.root)

    def test_failed_write_is_not_replayed(self):
        def broken():
            raise ConnectionError("coupure")

        with self.assertRaises(ConnectionError):
            self.call("ecrire", broken, confirmed=True, key="k")
        with self.assertRaisesRegex(RuntimeError, "résultat inconnu"):
            self.call("ecrire", confirmed=True, key="k")


class Transports(unittest.TestCase):
    def reasons(self, level, **conf):
        server = _server("claude", "projet", "s", conf, ".mcp.json")
        found = list(sessions.audit_server(server))
        self.assertNotIn(S, str(found))
        return [x[1].split(" ")[0] for x in found if x[0] == level]

    def test_rules(self):
        git = {"command": "uvx", "args": ["mcp-server-git==2026.12.25", "--repository", "."]}
        for conf, expected in (
            (git, []),
            ({"command": "uvx", "args": ["mcp-server-git"]}, ["aucun"]),
            ({}, ["transport"]),
            (git | {"env": {"HOST": "0.0.0.0"}}, ["écoute"]),  # noqa: S104
            (git | {"args": [*git["args"], "--host=0.0.0.0"]}, ["écoute"]),  # noqa: S104
            (git | {"env": {"API_TOKEN": S}}, ["secret"]),
            (git | {"env": {"API_TOKEN": "${API_TOKEN}"}}, []),
            (git | {"args": [*git["args"], "--token", S]}, ["secret"]),
            ({"url": "http://exemple.invalid/mcp", "headers": {"X": "1"}}, ["serveur"]),
            ({"url": "http://[x"}, ["URL"]),
            ({"url": f"https://h.invalid/mcp?token={S}"}, ["secret"]),
            ({"url": "https://h.invalid/mcp", "headers": {"Authorization": f"Bearer {S}"}}, ["secret"]),
            ({"url": "https://h.invalid/mcp", "headers": {"Authorization": "Bearer ${env:JETON}"}}, []),
        ):
            with self.subTest(str(conf).replace(S, "…")):
                self.assertEqual(self.reasons(sessions.BLOCK, **conf), expected)

    def test_reviews(self):
        self.assertEqual(self.reasons(sessions.REVIEW, url="https://h.invalid/sse"), ["transport", "serveur"])
        self.assertEqual(self.reasons(sessions.REVIEW, url="http://127.0.0.1:1/mcp"), ["écoute"])
        named = {"url": "http://127.0.0.1:1/mcp", "bearer_token_env_var": "J"}
        self.assertEqual(self.reasons(sessions.REVIEW, **named), [])
        self.assertEqual(self.reasons(sessions.REVIEW, command="x"), ["outils"])
        self.assertEqual(self.reasons(sessions.REVIEW, command="x", enabled_tools=[]), [])

    def test_audit_and_command(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            root = Path(folder)
            self.assertEqual(sessions.audit(root, root)["transports"], {})
            self.assertEqual(sessions.main(["--root", folder, "--projet"]), 0)
            (root / ".mcp.json").write_text(
                json.dumps({"mcpServers": {"a": {"command": "x"}, "b": {"command": "y"}}})
            )
            self.assertEqual(sessions.audit(root, root)["transports"], {"stdio": 2})
            (root / ".mcp.json").write_text("{")
            self.assertEqual(sessions.main(["--root", folder, "--projet"]), 1)
        self.assertIn("illisibles", out.getvalue())


class LabProtocol(unittest.TestCase):
    """Chemins d'erreur du laboratoire, que le laboratoire réel (CI, réseau coupé) n'emprunte pas."""

    def test_stdio_skips_unrelated_messages_then_reports_a_stopped_server(self):
        client = mcp_lab.Stdio.__new__(mcp_lab.Stdio)
        client.count = 0
        notice = {"jsonrpc": "2.0", "method": "notifications/message"}
        lines = json.dumps(notice) + "\n" + json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}) + "\n"
        client.process = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(lines))
        self.assertEqual(client.request("tools/list", {})["id"], 1)
        self.assertEqual(json.loads(client.process.stdin.getvalue())["method"], "tools/list")
        with self.assertRaisesRegex(RuntimeError, "serveur arrêté"):
            client.request("tools/list", {})

    def test_wait_port_gives_up(self):
        with (
            mock.patch.object(mcp_lab.socket, "create_connection", side_effect=OSError),
            mock.patch.object(mcp_lab.time, "sleep") as sleep,
            self.assertRaisesRegex(RuntimeError, "serveur HTTP absent"),
        ):
            mcp_lab.wait_port(1)
        self.assertEqual(sleep.call_count, 150)

    def test_network_probe(self):
        with mock.patch.object(mcp_lab.socket, "create_connection", side_effect=OSError):
            self.assertTrue(mcp_lab.network_is_closed())
        with mock.patch.object(mcp_lab.socket, "create_connection", return_value=contextlib.nullcontext()):
            self.assertFalse(mcp_lab.network_is_closed())

    def test_vulnerable_witness_only_replays_the_advisory(self):
        replay = mock.Mock(return_value=[{"cas": "témoin", "ok": True}])
        never = mock.Mock(side_effect=AssertionError("isolation non attendue sur le témoin"))
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(mcp_lab, "network_is_closed", return_value=True),
            mock.patch.object(mcp_lab, "ghsa", replay),
            mock.patch.object(mcp_lab, "stdio_isolation", never),
            mock.patch.object(mcp_lab, "http_isolation", never),
            mock.patch.object(mcp_lab, "authenticated", never),
            mock.patch.object(mcp_lab, "version", return_value="0"),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(mcp_lab.main(["--attendu", "vulnerable"]), 0)
        self.assertIs(replay.call_args.args[1], True)
        report = json.loads(out.getvalue())
        self.assertEqual(report["statut"], "PASS")
        self.assertNotIn("stdio", report)

    def test_failed_case_fails_the_lab(self):
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(mcp_lab, "network_is_closed", return_value=True),
            mock.patch.object(mcp_lab, "ghsa", return_value=[{"cas": "x", "ok": False}]),
            mock.patch.object(mcp_lab, "version", return_value="0"),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(mcp_lab.main(["--attendu", "vulnerable"]), 1)
        self.assertEqual(json.loads(out.getvalue())["statut"], "FAIL")


if __name__ == "__main__":
    unittest.main()
