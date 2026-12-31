"""Autorisation et exposition MCP : jetons synthétiques, serveur réel sur la boucle locale seulement."""

import base64
import contextlib
import hashlib
import hmac
import http.client
import http.server
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from devsec import mcp_auth, mcp_exposure
from devsec.mcp_auth import READ, WRITE, Denied, Guard, Rules
from devsec.sessions import Policy, Refused, SessionStore

KEY = b"cle-de-test-sans-valeur"
NOW = 1_800_000_000
CLAIMS = {"iss": "https://id.example.invalid", "aud": "https://mcp.example.invalid", "sub": "awa"}
CLAIMS |= {"exp": NOW + 600, "iat": NOW, "scope": "mcp:read depots:lire"}
RULES = {
    "issuer": CLAIMS["iss"],
    "audience": CLAIMS["aud"],
    "metadata": "https://mcp.example.invalid/.well-known/oauth-protected-resource",
    "tools": {"lire": (READ, "depots:lire"), "ecrire": (WRITE, "depots:ecrire")},
    "origins": frozenset({"https://poste.example.invalid"}),
}


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(key=KEY, **change):
    """Jeton HS256 de test. En production : clé publique et bibliothèque du fournisseur."""
    claims = {k: v for k, v in (CLAIMS | change).items() if v is not None}
    body = b64(b'{"alg":"HS256"}') + "." + b64(json.dumps(claims).encode())
    return body + "." + b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


def verify(text):
    body, _, mark = text.rpartition(".")
    if not hmac.compare_digest(mark, b64(hmac.new(KEY, body.encode(), hashlib.sha256).digest())):
        raise ValueError(f"signature refusée pour {text}")
    return json.loads(base64.urlsafe_b64decode(body.split(".")[1] + "=="))


def guard(**change):
    return Guard(Rules(**(RULES | change)), verify, lambda: NOW)


def call(name="lire", **extra):
    return json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name}} | extra
    ).encode()


class Tokens(unittest.TestCase):
    def denied(self, status, headers=None, body=b"", path="/mcp", method="POST", **change):
        headers = {"Authorization": f"Bearer {token()}"} if headers is None else headers
        with self.assertRaises(Denied) as seen:
            guard(**change).check(method, path, headers, body or call())
        self.assertEqual(seen.exception.status, status)
        return seen.exception

    def test_valid_authentication(self):
        headers = {"authorization": f"Bearer {token()}", "Origin": "https://poste.example.invalid"}
        owner, message = guard().check("POST", "/mcp", headers, call())
        self.assertEqual((owner.user, message["params"]["name"]), ("awa", "lire"))
        self.assertEqual(guard().check("GET", "/mcp", headers)[1], None)
        many = {"Authorization": f"Bearer {token(aud=['x', CLAIMS['aud']], scope=['mcp:read'])}"}
        body = json.dumps({"jsonrpc": "2.0", "method": "tools/list"}).encode()
        self.assertEqual(guard().check("POST", "/mcp", many, body)[0].user, "awa")

    def test_missing_authentication(self):
        answer = self.denied(401, {}).headers["WWW-Authenticate"]
        self.assertIn("resource_metadata=", answer)
        self.assertNotIn("error=", answer)

    def test_invalid_tokens(self):
        bad = {
            "expiré": token(exp=NOW),
            "trop long": token(exp=NOW + 90_000),
            "pas encore valable": token(nbf=NOW + 600),
            "émis dans le futur": token(iat=NOW + 600),
            "autre audience": token(aud="https://autre.example.invalid"),
            "autre émetteur": token(iss="https://pirate.example.invalid"),
            "autre clé": token(b"autre"),
            "sans fin": token(exp=None),
            "fin illisible": token(exp="demain"),
            "sans sujet": token(sub=" "),
            "illisible": "texte-sans-signature",
        }
        for name, text in bad.items():
            with self.subTest(name):
                refusal = self.denied(401, {"Authorization": f"Bearer {text}"})
                self.assertIn('error="invalid_token"', refusal.headers["WWW-Authenticate"])
                self.assertNotIn(text, str(refusal) + str(refusal.headers))
                self.assertIsNone(refusal.__cause__)
        for text in ("Basic abc", "Bearer ", "Bearer"):
            self.denied(401, {"Authorization": text})

    def test_two_headers_are_refused(self):
        pair = ("Authorization", f"Bearer {token()}")
        self.denied(401, [pair, pair])

    def test_scopes(self):
        self.denied(403, {"Authorization": f"Bearer {token(scope='autre')}"})
        answer = self.denied(403, {"Authorization": f"Bearer {token(scope='mcp:read')}"})
        self.assertIn('scope="depots:lire"', answer.headers["WWW-Authenticate"])

    def test_write_is_refused_without_its_own_scope(self):
        self.denied(403, body=call("ecrire"))
        good = {"Authorization": f"Bearer {token(scope='mcp:read depots:ecrire')}"}
        self.assertEqual(guard().check("POST", "/mcp", good, call("ecrire"))[0].user, "awa")

    def test_requests(self):
        headers = {"Authorization": f"Bearer {token()}"}
        self.denied(403, headers | {"Origin": "https://pirate.example.invalid"})
        self.denied(400, path="/mcp?access_token=x")
        self.denied(413, max_body=10)
        self.denied(403, body=call("inconnu"))
        self.denied(403, body=call(params=[]))
        for body in (b"[]", b"{", b"[" + call() + b"]", b'{"jsonrpc":"1.0"}', b"[" * 100_000):
            self.denied(400, body=body)

    def test_rate_limits(self):
        clock = [NOW]
        one = Guard(Rules(**(RULES | {"calls": 2, "clients": 3})), verify, lambda: clock[0])
        headers = {"Authorization": f"Bearer {token()}"}
        for peer in ("a", "b"):
            one.check("POST", "/mcp", headers, call(), peer)
        with self.assertRaises(Denied) as seen:  # même compte, autre adresse
            one.check("POST", "/mcp", headers, call(), "c")
        self.assertEqual((seen.exception.status, seen.exception.headers), (429, {"Retry-After": "60"}))
        clock[0] += 60
        one.check("POST", "/mcp", headers, call(), "c")
        for i in range(9):  # un trafic anonyme n'efface pas le compteur du compte
            with self.assertRaises(Denied):
                one.check("POST", "/mcp", {}, b"", f"x{i}")
        self.assertLessEqual(len(one._failures), 3)
        one.check("POST", "/mcp", headers, call(), "c")
        with self.assertRaises(Denied) as seen:
            one.check("POST", "/mcp", headers, call(), "c")
        self.assertEqual(seen.exception.status, 429)
        clock[0] += 60
        for _ in range(2):
            with self.assertRaises(Denied):
                one.check("POST", "/mcp", {}, b"", "d")
        with self.assertRaises(Denied) as seen:  # essais sans jeton limités aussi
            one.check("POST", "/mcp", {}, b"", "d")
        self.assertEqual(seen.exception.status, 429)
        one.check("POST", "/mcp", headers, call(), "d")  # sans bloquer un compte à la même adresse

    def test_undeclared_methods(self):
        one = Guard(Rules(**RULES), verify, lambda: NOW)
        headers = {"Authorization": f"Bearer {token()}"}

        def send(body, method="POST"):
            return one.check(method, "/mcp", headers, json.dumps({"jsonrpc": "2.0"} | body).encode())

        for name in ("ping", "notifications/initialized", "tools/list"):
            send({"method": name})
        send({"id": 1, "result": {}})
        for body in ({"method": "admin/supprimer"}, {"method": 1}, {"id": 1}):
            with self.assertRaises(Denied) as seen:
                send(body)
            self.assertEqual(seen.exception.status, 403)
        for method in ("post", "PUT", "OPTIONS"):
            with self.assertRaises(Denied) as seen:
                send({"method": "ping"}, method)
            self.assertEqual(seen.exception.status, 405)

    def test_rules_are_checked(self):
        for change in (
            {"issuer": ""},
            {"tools": {"x": ("admin", "s")}},
            {"tools": {"x": (READ, "")}},
            {"tools": {"x": (WRITE, "mcp:read")}},
            {"tools": {"x": (WRITE, "s"), "y": (READ, "s")}},
        ):
            with self.assertRaises(ValueError):
                Rules(**(RULES | change))


class Server(unittest.TestCase):
    """Le garde devant un vrai serveur HTTP, avec les sessions isolées de V4.8."""

    def setUp(self):
        store, one, logs = SessionStore(), guard(calls=20), []
        self.logs = logs

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    owner, message = one.check("POST", self.path, self.headers, body, self.client_address[0])
                    handle, headers = self.headers.get("Mcp-Session-Id"), {}
                    if message["method"] == "initialize":
                        headers["Mcp-Session-Id"] = store.open(owner, Policy(read=frozenset({"lire"})))
                        result = "ouvert"
                    else:
                        result = store.call(handle, owner, message["params"]["name"], lambda: owner.user)
                    self.answer(200, headers, {"result": result})
                except Denied as refusal:
                    self.answer(refusal.status, refusal.headers, {"error": refusal.reason})
                except Refused:
                    self.answer(404, {}, {"error": "session refusée"})

            def answer(self, status, headers, data):
                body = json.dumps(data).encode()
                self.send_response(status)
                for name, value in (headers | {"Content-Length": str(len(body))}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, text, *args):
                logs.append(text % args)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, body, text=None, session=None):
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        headers = {"Authorization": f"Bearer {text}"} if text else {}
        link.request("POST", "/mcp", body, headers | ({"Mcp-Session-Id": session} if session else {}))
        answer = link.getresponse()
        data = answer.read().decode()
        link.close()
        return answer.status, data, answer.headers

    def test_sessions_are_bound_to_the_authenticated_user(self):
        start = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize"}).encode()
        self.assertEqual(self.post(start)[0], 401)
        awa, binta = token(), token(sub="binta")
        status, _, headers = self.post(start, awa)
        handle = headers["Mcp-Session-Id"]
        self.assertEqual(status, 200)
        self.assertEqual(self.post(call(), awa, handle)[:2], (200, '{"result": "awa"}'))
        self.assertEqual(self.post(call(), binta, handle)[0], 404)  # identifiant volé
        self.assertEqual(self.post(call(), None, handle)[0], 401)  # la session n'authentifie pas

    def test_no_secret_in_answers_or_logs(self):
        text = token(b"autre")
        status, data, headers = self.post(call(), text)
        self.assertEqual(status, 401)
        self.assertNotIn(text, data + str(headers) + "".join(self.logs))


class Exposure(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def audit(self, registry=None):
        return mcp_exposure.audit(self.root, project_only=True, registry=registry)

    def reasons(self, conf, name="essai", registry=None):
        self.write(".mcp.json", json.dumps({"mcpServers": {name: conf}}))
        return " | ".join(x["motif"] for x in self.audit(registry)["constats"])

    def test_published_ports(self):
        for text in (
            "8000",
            "80:80",
            "0.0.0.0:80:80",
            "[::]:80:80",
            "${P}:80",
            "10.0.0.1:80:80/tcp",
            "x",
            "0.0.0.0::80",
            "[::]::80",
            "*:80:80",
            "${BIND:?x}:80:80",
            "${PORT:?x}:80",
            "127.evil:1:1",
        ):
            self.assertTrue(mcp_exposure.published(text), text)
        for text in (
            "127.0.0.1:80:80",
            "[::1]:80:80",
            "${H:-127.0.0.1}:80:80",
            "localhost:1:1",
            "127.0.0.1::80",
        ):
            self.assertFalse(mcp_exposure.published(text), text)

    def test_declared_servers(self):
        def docker(*args):
            return self.reasons({"command": "docker", "args": ["run", *args, "ghcr.io/exemple/mcp:1"]})

        self.assertIn(
            "port ouvert", self.reasons({"command": "npx", "args": ["-y", "x@1.0.0", "--port", "1"]})
        )
        bound = {"command": "npx", "args": ["-y", "x@1.0.0", "--port", "1", "--host", "127.0.0.1"]}
        self.assertNotIn("port ouvert", self.reasons(bound))
        for args in (["-p", "80:80"], ["-p80:80"], ["--publish=80:80"], ["-P"], ["--network=host"]):
            self.assertRegex(docker(*args), "interfaces|publiés|hôte", args)
        self.assertIn("privilégié", docker("--privileged"))
        self.assertIn("démon", docker("-v", "/var/run/docker.sock:/x"))
        self.assertNotRegex(docker("-p", "127.0.0.1:80:80", "--network", "none"), "interfaces|hôte")
        for args in (["-dp", "80:80"], ["-itp80:80"], ["-p", "0.0.0.0::80"]):
            self.assertIn("interfaces", docker(*args), args)
        listed = {"command": ["docker", "run", "--privileged", "ghcr.io/exemple/mcp:1"]}
        self.assertIn("privilégié", self.reasons(listed))
        for args in (["-p", "3.12", "mcp-server-time==1.0"], ["--python=3.12", "mcp-server-time==1.0"]):
            self.assertNotIn("port ouvert", self.reasons({"command": "uvx", "args": args}), args)
        for args in (["-y", "-p", "@x/y@1.0.0", "y"], ["-y", "--package=@x/y@1.0.0", "y"]):
            self.assertNotIn("port ouvert", self.reasons({"command": "npx", "args": args}), args)
        for args in (["--port", "1"], ["--http"], ["--transport", "sse"]):
            self.assertIn("port ouvert", self.reasons({"command": "npx", "args": ["x@1.0.0", *args]}), args)
        remote = ["x@1.0.0", "--transport", "streamable-http", "--host", "192.168.1.9"]
        self.assertIn("hors de la boucle", self.reasons({"command": "npx", "args": remote}))
        for env in ({"FASTMCP_HOST": "0.0.0.0"}, {"ADRESSE": "::"}, {"MCP_HOST": "192.168.1.9"}):  # noqa: S104
            self.assertIn("variable", self.reasons({"command": "npx", "args": ["x@1.0.0"], "env": env}), env)
        for args in (["-dp", "80:80"], ["--network=host"], ["--privileged"]):
            local = {"command": "docker", "args": ["run", *args, "mcp-local"]}
            self.assertRegex(self.reasons(local), "interfaces|hôte|privilégié", args)
        for text in ("npx -y x@1.0.0 --port 80 --host 0.0.0.0", "docker run -p 80:80 mcp-local"):
            self.assertIn("interfaces", self.reasons({"command": text}), text)
        gateway = {
            "command": "docker",
            "args": ["mcp", "gateway", "run", "--port", "80", "--transport", "sse"],
        }
        self.assertIn("port ouvert", self.reasons(gateway))
        for args in (
            ["-i", "--rm", "x/mcp:1", "-p", "profil"],
            ["-i", "-e", "A", "mcp-local", "-p", "80:80"],
        ):
            self.assertNotIn("publié", self.reasons({"command": "docker", "args": ["run", *args]}), args)
        for args in (["-p80:80"], ["-e", "A=1", "-itp", "80:80"], ["-v", "/var/run/docker.sock:/s"]):
            conf = {"command": "docker", "args": ["container", "run", *args, "mcp-local"]}
            self.assertRegex(self.reasons(conf), "publié|démon", args)
        for args in (["-t", "sse"], ["--transport", "streamable_http"]):
            self.assertIn("port ouvert", self.reasons({"command": "npx", "args": ["x@1.0.0", *args]}), args)
        by_env = {"command": "npx", "args": ["x@1.0.0"], "env": {"MCP_TRANSPORT": "sse"}}
        self.assertIn("port ouvert", self.reasons(by_env))
        by_env["env"]["MCP_HOST"] = "127.0.0.1"
        self.assertNotIn("port ouvert", self.reasons(by_env))
        for command, args in (
            ("npx", ["-y", "x@1.0.0", "-p", "profil"]),
            ("uvx", ["-p", "3.12", "--from=x==1.0", "y"]),
        ):
            self.assertNotIn("port ouvert", self.reasons({"command": command, "args": args}), args)
        self.assertIn("exécution", self.reasons({"url": "http://127.0.0.1:1/mcp"}, "shell"))
        refused = {"entrees": [{"nom": "x", "statut": "BLOCKED", "ecosysteme": "npm", "versions": ""}]}
        self.assertIn("sans motif", self.reasons({"command": "npx", "args": ["x@1.0.0"]}, registry=refused))

    def test_compose(self):
        self.write(
            "compose.yaml",
            "# essai\nservices:\n  mcp-git:\n    image: exemple/x\n    ports:\n      - '8000:8000'\n"
            "      - 127.0.0.1:1:1\n    environment:\n      A: 1\n    network_mode: host\n"
            "  outil:\n    image: exemple/mcp\n    ports: ['1:1']\n    volumes:\n"
            "      - /var/run/docker.sock:/x\n  long-mcp:\n    ports:\n      - target: 80\n"
            "        published: 80\n  sur-mcp:\n    ports:\n      - target: 80\n        published: 80\n"
            "        host_ip: 127.0.0.1\n  base:\n    ports:\n      - 5432:5432\nvolumes:\n  mcp: {}\n",
        )
        rows = {(x["ou"], x["motif"]) for x in self.audit()["constats"]}
        self.assertEqual(
            rows,
            {
                ("compose.yaml:6", "mcp-git : port publié sur toutes les interfaces"),
                ("compose.yaml:10", "mcp-git : réseau de l'hôte partagé"),
                ("compose.yaml:13", "outil : port publié sur toutes les interfaces"),
                ("compose.yaml:15", "outil : accès au démon Docker"),
                ("compose.yaml:18", "long-mcp : port publié sur toutes les interfaces"),
            },
        )

    def test_compose_forms_that_hid_a_port(self):
        head = "services:\n  mcp:\n    image: exemple/x\n"
        exposed = (
            head + "    ports:\n      - target: 80\n        host_ip: 127.0.0.1\n      - target: 81\n",
            head + "    ports:\n      - {target: 80, published: 80}\n",
            head + "    ports: ['127.0.0.1:1:1', '80:80']\n",
            head + "    ports: [{target: 80, host_ip: 127.0.0.1}, {target: 81, published: 81}]\n",
            "services:\n  a:\n    build: ./mcp-server\n    ports:\n      - 80:80\n",
            "services:\n  a:\n    command:\n      - uvx\n      - mcpo\n    ports:\n    - 80:80\n",
            "services:\n  a:\n    command: fastmcp run\n    ports:\n      - 80:80\n",
            "services:\n  a:\n    image: x/mcpo:main\n    privileged: true\n",
            '"services":\n  mcp:\n    ports:\n      - 80:80\n',
            "services:\n  db:\n    image: x\n  mcp-git: &m\n    ports:\n      - 80:80\n",
        )
        for text in exposed:
            with self.subTest(text):
                self.write("compose.yaml", text)
                self.assertTrue(self.audit()["constats"])
        unread = (
            head + "    ports: [\n      '80:80'\n    ]\n",
            head + "    ports: [\n      '80:80',\n",
            head + "    <<: *base\n",
            head + "    ports: *p\n",
            "services: {mcp: {ports: ['80:80']}}\n",
            "services:\n  mcp: {ports: ['80:80']}\n",
        )
        for text in unread:
            with self.subTest(text):
                self.write("compose.yaml", text)
                report = self.audit()
                self.assertFalse(report["conforme"], report)
        safe = (
            head + "    ports:\n      - target: 80\n        host_ip: 127.0.0.1\n    expose:\n      - 80\n",
            head + "    ports:\n      - {target: 80, host_ip: 127.0.0.1}\n",
            head + "    ports: [{target: 80, host_ip: 127.0.0.1}]\n    logging: *l\n",
        )
        for text in safe:
            self.write("compose.yaml", text)
            self.assertTrue(self.audit()["conforme"], text)

    def test_image_behind_an_anchor_is_unread(self):
        head = "x-i: &i x/mcp:1\nservices:\n  api:\n"
        for body in ("    image: *i\n", "    <<: *i\n"):
            self.write("compose.yaml", head + body + "    ports:\n      - 80:80\n")
            self.assertFalse(self.audit()["conforme"], body)

    def test_compose_files_complete_each_other(self):
        self.write("compose.yaml", "services:\n  api:\n    image: x/mcp\n")
        self.write("compose.override.yaml", "services:\n  api:\n    ports:\n      - 80:80\n")
        self.assertEqual([x["ou"] for x in self.audit()["constats"]], ["compose.override.yaml:4"])

    def test_images_named_otherwise(self):
        for name in ("Containerfile", "mcp.Dockerfile", "build/Dockerfile"):
            self.write(name, 'CMD ["mcp", "--host", "0.0.0.0"]\n')
        self.assertEqual(len(self.audit()["constats"]), 3)

    def test_unreadable_folder_is_reported(self):
        self.write("prive/compose.yaml", "services:\n")

        def walk(top, onerror=None):
            onerror(PermissionError(13, "x", str(self.root / "prive")))
            return iter(())

        with mock.patch.object(mcp_exposure.os, "walk", walk):
            report = self.audit()
        self.assertEqual((report["conforme"], report["illisibles"]), (False, ["prive : lecture refusée"]))

    def test_proxies_images_and_unreadable_files(self):
        self.write("Caddyfile", "exemple.invalid {\n  reverse_proxy mcp:8000\n  file_server\n}\n")
        self.write("nginx/site.conf", "location /mcp { proxy_pass http://x; }\n")
        self.write("Dockerfile.mcp", 'CMD ["mcp", "--host", "0.0.0.0"]\n')
        self.write("node_modules/compose.yml", "services:\n")
        (self.root / "docker-compose.yml").write_bytes(b"\xff\xfe\xff")
        report = self.audit()
        self.assertEqual(
            [x["ou"] for x in report["constats"]], ["Caddyfile:2", "Dockerfile.mcp:1", "nginx/site.conf:1"]
        )
        self.assertEqual((report["conforme"], report["illisibles"]), (False, ["docker-compose.yml"]))

    def test_command(self):
        def run():
            with contextlib.redirect_stdout(io.StringIO()):
                return mcp_exposure.main(["--root", str(self.root), "--projet"])

        self.assertEqual(run(), 0)
        self.reasons({"command": "uvx", "args": ["okx-mcp==0.1.0"]})
        self.assertEqual(run(), 1)
        with mock.patch.object(mcp_exposure.quarantine, "current", side_effect=ValueError):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(run(), 2)

    def test_module_starts_nothing(self):
        text = Path(mcp_auth.__file__).read_text("utf-8") + Path(mcp_exposure.__file__).read_text("utf-8")
        for word in ("import socket", "http.server", "subprocess", "urlopen"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
