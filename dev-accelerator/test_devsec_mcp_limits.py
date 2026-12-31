"""Limites MCP : contrat ASGI partout, vrai serveur du SDK MCP sur la boucle locale là où il est installé."""

import asyncio
import contextlib
import http.client
import importlib.util
import itertools
import json
import socket
import threading
import time
import unittest

from devsec.mcp_limits import Limits, Protect, Refusal, check_message

REAL = all(importlib.util.find_spec(x) for x in ("mcp", "uvicorn"))
CALL = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
JSON = [(b"content-type", b"application/json")]


def encode(value):
    return json.dumps(value).encode()


class Client:
    """Serveur HTTP réduit au contrat ASGI : événements reçus fournis, événements émis gardés."""

    def __init__(self, *parts, method="POST", headers=JSON, peer="a", kind="http", version="1.1"):
        self.parts = list(parts)
        self.scope = {"type": kind, "method": method, "headers": headers, "http_version": version}
        self.scope |= {"client": (peer, 1)} if peer else {}
        self.sent = []

    async def receive(self):
        if self.parts:
            part = self.parts.pop(0)
            if isinstance(part, dict):
                return part
            return {"type": "http.request", "body": part, "more_body": bool(self.parts)}
        await asyncio.sleep(60)

    async def send(self, event):
        self.sent.append(event)

    async def to(self, app):
        await app(self.scope, self.receive, self.send)
        return self

    @property
    def status(self):
        return self.sent[0]["status"] if self.sent else None

    @property
    def body(self):
        return b"".join(x.get("body", b"") for x in self.sent[1:])


class App:
    """Application témoin : garde ce qui lui parvient."""

    def __init__(self, answer=(b"ok",), wait=0, length=False):
        self.seen, self.answer, self.wait, self.length = [], answer, wait, length

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return self.seen.append("lifespan")
        event = await receive() if scope["method"] != "GET" else {}
        self.seen.append(event.get("body"))
        await asyncio.sleep(self.wait)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for i, part in enumerate(self.answer, 1):
            await send({"type": "http.response.body", "body": part, "more_body": i < len(self.answer)})


def run(app, client):
    return asyncio.run(asyncio.wait_for(client.to(app), 20))


class Settings(unittest.TestCase):
    def test_invalid_limits(self):
        for change in (
            {"body": 0},
            {"body": True},
            {"body": 1.5},
            {"depth": "3"},
            {"batch": -1},
            {"batch": 101},
            {"call_seconds": float("inf")},
            {"call_seconds": float("nan")},
            {"calls": 2},
            {"streams": 1},
        ):
            with self.subTest(change), self.assertRaises(ValueError):
                Limits(**change)


class Messages(unittest.TestCase):
    def refused(self, body, **change):
        with self.assertRaises(Refusal) as seen:
            check_message(body, Limits(**change))
        self.assertEqual(seen.exception.status, 400)
        return seen.exception.reason

    def test_batches(self):
        self.assertEqual(check_message(encode(CALL), Limits()), 1)
        self.assertIn("refusés", self.refused(encode([CALL])))
        self.assertEqual(check_message(encode([CALL] * 5), Limits(batch=5)), 5)
        self.refused(encode([CALL] * 6), batch=5)
        self.refused(b"[]", batch=5)

    def test_unreadable_messages(self):
        for body in (b"", b"{", b"\xff\xfe", b"[" * 100_000, b"1" * 10_000):
            with self.subTest(body[:5]):
                self.assertEqual(self.refused(body), "message illisible")

    def test_depth(self):
        def nested(count):
            return b'{"a":' * count + b"1" + b"}" * count

        self.assertEqual(check_message(nested(64), Limits()), 1)
        self.assertIn("imbriqué", self.refused(nested(65)))


class Requests(unittest.TestCase):
    def test_accepted_message_arrives_whole(self):
        app, body = App(), encode(CALL)
        client = run(Protect(app), Client(body[:7], body[7:]))
        self.assertEqual((client.status, client.body, app.seen), (200, b"ok", [body]))

    def test_requests_without_body(self):
        app = App()
        self.assertEqual(run(Protect(app), Client(b"", method="DELETE", headers=[])).status, 200)
        self.assertEqual(run(Protect(app), Client(method="GET", headers=[], peer=None)).status, 200)

    def test_oauth_form(self):
        form = [(b"Content-Type", b"application/x-www-form-urlencoded; charset=utf-8")]
        self.assertEqual(run(Protect(App()), Client(b"grant_type=x", headers=form)).status, 200)
        self.assertEqual(run(Protect(App()), Client(b"grant_type=x", headers=form + JSON)).status, 400)

    def test_refused_before_the_application(self):
        size, packed = b"content-length", b"content-encoding"
        for status, headers, parts in (
            (413, [(size, b"101")], []),
            (413, [(size, b"9" * 5000)], []),
            (413, [], [b"x" * 60, b"x" * 60]),
            (400, [(size, b"5"), (size, b"5")], []),
            (400, [(size, b"-5")], []),
            (415, [(packed, b"gzip")], []),
            (400, [], [encode([CALL])]),
        ):
            with self.subTest(status=status, headers=headers):
                app = App()
                client = run(Protect(app, Limits(body=100)), Client(*parts, headers=JSON + headers))
                self.assertEqual((client.status, app.seen), (status, []))
                self.assertIn("error", json.loads(client.body))
                self.assertIn((b"connection", b"close"), client.sent[0]["headers"])

    def test_http2_has_no_connection_header(self):
        client = run(Protect(App()), Client(b"{", version="2"))
        self.assertNotIn(b"connection", dict(client.sent[0]["headers"]))

    def test_slow_body(self):
        app = App()
        client = run(
            Protect(app, Limits(body_seconds=0.05)),
            Client({"type": "http.request", "body": b"{", "more_body": True}),
        )
        self.assertEqual((client.status, app.seen), (408, []))

    def test_client_gone(self):
        app = App()
        guard = Protect(app)
        self.assertEqual(run(guard, Client({"type": "http.disconnect"})).sent, [])
        self.assertEqual((app.seen, dict(guard.active["appel"])), ([], {}))

    def test_other_protocols(self):
        app = App()
        run(Protect(app), Client(kind="lifespan"))
        self.assertEqual(app.seen, ["lifespan"])
        self.assertEqual(run(Protect(app), Client(kind="websocket")).sent[0]["type"], "websocket.close")


class Replies(unittest.TestCase):
    def test_large_reply_is_replaced(self):
        client = run(Protect(App([b"x" * 200]), Limits(response=100)), Client(encode(CALL)))
        self.assertEqual(client.status, 500)
        self.assertNotIn(b"xx", client.body)

    def test_started_reply_is_cut(self):
        client = run(Protect(App([b"x" * 60] * 3), Limits(response=100)), Client(encode(CALL)))
        self.assertEqual((client.status, client.body), (200, b"x" * 60))
        self.assertTrue(client.sent[-1]["more_body"])  # incomplète : le serveur HTTP coupe la connexion

    def test_an_application_hiding_the_error_sends_nothing_more(self):
        async def stubborn(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            for _ in range(3):
                with contextlib.suppress(RuntimeError):
                    await send({"type": "http.response.body", "body": b"x" * 60, "more_body": True})

        client = run(Protect(stubborn, Limits(response=100)), Client(encode(CALL)))
        self.assertEqual(client.body, b"x" * 60)

    def test_long_call(self):
        guard = Protect(App(wait=30), Limits(call_seconds=0.05))
        self.assertEqual(run(guard, Client(encode(CALL))).status, 504)
        self.assertEqual(dict(guard.active["appel"]), {})

        async def endless(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"x", "more_body": True})
            await asyncio.sleep(30)

        client = run(Protect(endless, Limits(call_seconds=0.05)), Client(encode(CALL)))
        self.assertEqual((client.status, len(client.sent)), (200, 2))

    def test_application_errors_are_not_hidden_and_free_the_slot(self):
        async def broken(scope, receive, send):
            raise KeyError("panne")

        guard = Protect(broken)
        with self.assertRaises(KeyError):
            run(guard, Client(encode(CALL)))
        self.assertEqual(dict(guard.active["appel"]), {})


class Slots(unittest.TestCase):
    def statuses(self, guard, *clients):
        async def together():
            await asyncio.gather(*(x.to(guard) for x in clients))

        asyncio.run(asyncio.wait_for(together(), 20))
        return [x.status for x in clients]

    def test_simultaneous_calls(self):
        guard = Protect(App(wait=0.1), Limits(calls=3, calls_per_client=2))
        clients = [Client(encode(CALL), peer=x) for x in "aaabb"]
        self.assertEqual(self.statuses(guard, *clients), [200, 200, 429, 200, 503])
        self.assertIn((b"retry-after", b"1"), clients[2].sent[0]["headers"])
        self.assertEqual(dict(guard.active["appel"]), {})
        self.assertEqual(run(guard, Client(encode(CALL))).status, 200)

    def test_streams_do_not_use_call_slots(self):
        guard = Protect(App(wait=0.1), Limits(calls=1, calls_per_client=1, streams=2, streams_per_client=1))
        clients = [Client(method="GET", peer=x) for x in "aabc"] + [Client(encode(CALL))]
        self.assertEqual(self.statuses(guard, *clients), [200, 429, 200, 503, 200])

    def test_identity(self):
        guard = Protect(App(wait=0.1), Limits(calls_per_client=1), lambda scope: scope["headers"][-1][1])
        clients = [Client(encode(CALL), headers=[*JSON, (b"x-compte", x)]) for x in (b"a", b"a", b"b")]
        self.assertEqual(self.statuses(guard, *clients), [200, 429, 200])


INIT = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "essai", "version": "1"}}
IDS = itertools.count(1)  # le SDK confond deux appels de même identifiant dans une session
SMALL = Limits(body=50_000, body_seconds=1, response=100_000, call_seconds=2, calls=6, calls_per_client=3)


@unittest.skipUnless(REAL, "SDK MCP absent : essai fait par le laboratoire de la CI")
class RealServer(unittest.TestCase):
    """Disponibilité : pendant chaque abus, un autre client reçoit toujours sa réponse."""

    @classmethod
    def setUpClass(cls):
        cls.guard, cls.port, stop = cls.start(protected=True)
        cls.addClassCleanup(stop)

    @staticmethod
    def start(protected):
        import uvicorn
        from mcp.server.mcpserver import MCPServer

        server = MCPServer("essai")

        @server.tool()
        async def attendre(secondes: float) -> str:
            await asyncio.sleep(secondes)
            return "fini"

        @server.tool()
        def remplir(octets: int) -> str:
            return "x" * octets

        app = server.streamable_http_app(host="127.0.0.1")
        guard = Protect(app, SMALL, lambda scope: dict(scope["headers"]).get(b"x-compte", b"anonyme"))
        probe = socket.create_server(("127.0.0.1", 0))
        served = guard if protected else app
        web = uvicorn.Server(uvicorn.Config(served, log_level="critical", timeout_graceful_shutdown=1))
        thread = threading.Thread(target=web.run, args=([probe],), daemon=True)
        thread.start()
        limit = time.monotonic() + 20
        while not web.started and time.monotonic() < limit:
            time.sleep(0.02)

        def stop():
            web.should_exit = True
            thread.join(20)
            probe.close()

        return guard, probe.getsockname()[1], stop

    def headers(self, account, session=None):
        head = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        head |= {"X-Compte": account}
        if session:
            head |= {"Mcp-Session-Id": session, "MCP-Protocol-Version": INIT["protocolVersion"]}
        return head

    def post(self, message, account="anne", session=None, **extra):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        with contextlib.closing(link):
            link.request("POST", "/mcp", encode(message), self.headers(account, session) | extra)
            answer = link.getresponse()
            return answer.status, answer.read(), answer.getheader("Mcp-Session-Id")

    def open(self, account="anne"):
        status, _, session = self.post(
            {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": INIT}, account
        )
        self.assertEqual(status, 200)
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, account, session)
        return session

    def tool(self, name, account, session, **arguments):
        params = {"name": name, "arguments": arguments}
        return self.post(
            {"jsonrpc": "2.0", "id": next(IDS), "method": "tools/call", "params": params}, account, session
        )

    def raw(self, account, *headers, start=b""):
        """Requête écrite à la main, pour ne pas envoyer tout ce qui est annoncé."""
        link = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        self.addCleanup(link.close)
        lines = ["POST /mcp HTTP/1.1", f"Host: 127.0.0.1:{self.port}", "Content-Type: application/json"]
        lines += ["Accept: application/json, text/event-stream", f"X-Compte: {account}", *headers]
        link.sendall("\r\n".join(lines).encode() + b"\r\n\r\n" + start)
        return link

    @staticmethod
    def status(link):
        return int(link.recv(4096).split(b" ", 2)[1])

    def served(self, account="bob"):
        """Un client honnête ouvre une session et obtient une réponse en moins de deux secondes."""
        begin = time.monotonic()
        status, body, _ = self.tool("attendre", account, self.open(account), secondes=0)
        self.assertEqual((status, b"fini" in body), (200, True))
        self.assertLess(time.monotonic() - begin, 2)

    def settled(self):
        limit = time.monotonic() + 5
        while self.guard.active["appel"] and time.monotonic() < limit:
            time.sleep(0.02)
        self.assertEqual(dict(self.guard.active["appel"]), {})

    def test_huge_bodies(self):
        begin = time.monotonic()
        self.assertEqual(self.status(self.raw("eve", "Content-Length: 10000000000")), 413)
        self.assertLess(time.monotonic() - begin, 1)
        block = b"1000\r\n" + b"x" * 4096 + b"\r\n"
        self.assertEqual(self.status(self.raw("eve", "Transfer-Encoding: chunked", start=block * 13)), 413)
        self.served()

    def test_slow_bodies(self):
        links = [self.raw("eve", "Content-Length: 100", start=b"{") for _ in range(3)]
        limit = time.monotonic() + 0.8
        while self.guard.active["appel"][b"eve"] < 3 and time.monotonic() < limit:
            time.sleep(0.01)
        self.assertEqual(self.post(CALL, "eve")[0], 429)
        self.served()
        self.assertEqual([self.status(x) for x in links], [408] * 3)
        self.settled()

    def test_batches_and_disguised_messages(self):
        session = self.open()
        self.assertEqual(self.post([CALL] * 200, "anne", session)[0], 400)
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        status, body, _ = self.post([CALL] * 200, "anne", session, **form)
        self.assertGreaterEqual(status, 400, "le SDK doit refuser un message déguisé en formulaire")
        self.assertNotIn(b'"result"', body)
        self.served()

    def test_simultaneous_calls(self):
        session, seen = self.open("eve"), []
        threads = [
            threading.Thread(target=lambda: seen.append(self.tool("attendre", "eve", session, secondes=1)[0]))
            for _ in range(8)
        ]
        for x in threads:
            x.start()
        self.served()
        for x in threads:
            x.join(20)
        self.assertEqual(sorted(seen), [200] * 3 + [429] * 5)
        self.settled()

    def test_large_replies(self):
        session = self.open()
        self.assertEqual(self.tool("remplir", "anne", session, octets=1000)[0], 200)
        try:
            status, body, _ = self.tool("remplir", "anne", session, octets=200_000)
        except (http.client.HTTPException, ConnectionError):
            status, body = None, b""  # réponse déjà commencée : connexion coupée
        self.assertNotEqual(status, 200)
        self.assertNotIn(b"xxxx", body)
        self.served()

    def test_long_calls(self):
        session, begin = self.open(), time.monotonic()
        with contextlib.suppress(http.client.HTTPException, ConnectionError):
            self.assertEqual(self.tool("attendre", "anne", session, secondes=6)[0], 504)
        self.assertLess(time.monotonic() - begin, 5)
        self.settled()
        self.served("anne")

    def test_abrupt_disconnections(self):
        for _ in range(10):
            self.raw("eve", "Content-Length: 100", start=b"{").close()
            self.settled()
        self.served("eve")

    def test_unprotected_witness(self):
        """Sans l'enveloppe, le même serveur attend un corps lent au-delà du délai."""
        _, port, stop = self.start(protected=False)
        self.addCleanup(stop)
        self.port = port
        link = self.raw("eve", "Content-Length: 100", start=b"{")
        link.settimeout(SMALL.body_seconds + 1)
        with self.assertRaises(TimeoutError):
            link.recv(1)


if __name__ == "__main__":
    unittest.main()
