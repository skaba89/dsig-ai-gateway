"""Laboratoire MCP réel, jetable et sans réseau externe : GHSA-wmqp-mjqx-wrvr et isolation des transports.

À lancer par un Python où mcp-server-git est installé, dans un espace réseau réduit à la boucle locale.
Dépôts temporaires et jetons factices seulement. Protocole parlé directement, sans client complaisant.
"""

import argparse
import http.client
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path

from devsec.redact import redact_git
from devsec.sessions import Owner, Policy, Refused, SessionStore

TOKEN = "Zq7" + "fAkE0" * 5
INIT = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "labo", "version": "1"}}


def network_is_closed():
    """Vrai si aucune route externe n'existe."""
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=2):
            return False
    except OSError:
        return True


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)  # noqa: S603, S607


def repository(folder, name, text):
    path = folder / name
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    for i in range(2):
        (path / "a.txt").write_text(f"{text} {i}\n" * 30, encoding="utf-8")
        git(path, "add", "-A")
        git(path, "commit", "-qm", f"{text} {i}")
    return path


def partial_clone(folder, source):
    git(source, "config", "uploadpack.allowFilter", "true")
    git(
        folder, "clone", "-q", "--no-local", "--filter=blob:none", "--no-checkout", source.as_uri(), "partiel"
    )
    return folder / "partiel"


class Stdio:
    """Un serveur mcp-server-git par client, comme le lancent les assistants."""

    def __init__(self, *args):
        self.process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "mcp_server_git", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        self.errors = []
        threading.Thread(target=lambda: self.errors.extend(self.process.stderr), daemon=True).start()
        self.count = 0
        self.request("initialize", INIT)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.count += 1
        self.send({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params})
        while line := self.process.stdout.readline():
            answer = json.loads(line)
            if answer.get("id") == self.count:
                return answer
        raise RuntimeError("serveur arrêté")

    def tool(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        self.process.stdin.close()
        self.process.wait(20)
        return "".join(self.errors)


class Http:
    """Client Streamable HTTP minimal, avec contrôle complet des en-têtes."""

    def __init__(self, port, headers=None):
        self.port, self.headers, self.session, self.count = port, headers or {}, None, 0

    def send(self, body, method="POST", **extra):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self.session:
            headers |= {"Mcp-Session-Id": self.session, "MCP-Protocol-Version": INIT["protocolVersion"]}
        headers |= {k.replace("_", "-"): v for k, v in extra.items()}
        link.request(method, "/mcp", json.dumps(body) if body else None, headers)
        answer = link.getresponse()
        text = answer.read().decode()
        link.close()
        found = [json.loads(x[5:]) for x in text.splitlines() if x.startswith("data:") and x[5:].strip()]
        if not found and text.startswith("{"):
            found = [json.loads(text)]
        return answer.status, found[-1] if found else text, answer.headers.get("Mcp-Session-Id")

    def request(self, method, params, **extra):
        self.count += 1
        return self.send({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params}, **extra)

    def open(self):
        status, answer, self.session = self.request("initialize", INIT)
        if status == 200:
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return status, answer

    def tool(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_port(port):
    for _ in range(150):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("serveur HTTP absent")


def http_server(*args):
    port = free_port()
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "mcp_server_git", "--transport", "streamable-http", *args],
        env=os.environ | {"HOST": "127.0.0.1", "PORT": str(port)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wait_port(port)
    return process, port


class Refuse(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="labo"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *_):
        pass


def ghsa(folder, expect_leak):
    """Rejoue l'avis sur les deux transports. expect_leak : version vulnérable, le témoin doit divulguer."""
    source = repository(folder, "source", "contenu")
    partial = partial_clone(folder, source)
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    port, closed = stub.server_address[1], free_port()
    rows = []
    process, http_port = http_server("--repository", str(partial))
    try:
        for name, url, leaks in (
            ("utilisateur, 401", f"http://{TOKEN}@127.0.0.1:{port}/r.git", True),
            ("requête, port fermé", f"http://127.0.0.1:{closed}/r.git?private_token={TOKEN}", True),
            ("fragment, port fermé", f"http://127.0.0.1:{closed}/r.git#{TOKEN}", True),
            ("mot de passe, 401", f"http://u:{TOKEN}@127.0.0.1:{port}/r.git", False),
        ):
            git(partial, "config", "remote.origin.url", url)
            local = Stdio("--repository", str(partial))
            remote = Http(http_port)
            remote.open()
            for transport, answer in (
                ("stdio", local.tool("git_diff", repo_path=str(partial), target="HEAD~1")),
                ("http", remote.tool("git_diff", repo_path=str(partial), target="HEAD~1")[1]),
            ):
                text = json.dumps(answer)
                found = TOKEN in text
                rows.append(
                    {
                        "cas": f"{name}, {transport}",
                        "erreur_outil": answer["result"].get("isError") is True,
                        "divulgation": found,
                        "masque_dsig": TOKEN not in redact_git(text),
                        "ok": answer["result"].get("isError") is True
                        and found == (expect_leak and leaks)
                        and TOKEN not in redact_git(text),
                    }
                )
            local.close()
    finally:
        process.terminate()
        process.wait(20)
        stub.shutdown()
    return rows


def check(rows, name, good):
    rows.append({"cas": name, "ok": bool(good)})


def stdio_isolation(folder):
    rows = []
    kora, gsp = repository(folder, "kora", "KORA-PRIVE"), repository(folder, "gsp", "GSP-PRIVE")
    one, two = Stdio("--repository", str(kora)), Stdio("--repository", str(gsp))
    check(
        rows,
        "chaque client lit son projet",
        "KORA-PRIVE" in json.dumps(one.tool("git_log", repo_path=str(kora)))
        and "GSP-PRIVE" in json.dumps(two.tool("git_log", repo_path=str(gsp))),
    )
    crossed = json.dumps(one.tool("git_log", repo_path=str(gsp)))
    check(rows, "projet voisin refusé", '"isError": true' in crossed and "GSP-PRIVE" not in crossed)
    with ThreadPoolExecutor(2) as pool:
        loop = pool.map(
            lambda x: [
                json.dumps(x[0].tool("git_show", repo_path=str(x[1]), revision="HEAD")) for _ in range(20)
            ],
            ((one, kora), (two, gsp)),
        )
        mine, other = loop
    check(
        rows,
        "40 appels concurrents sans mélange",
        all("KORA" in x and "GSP" not in x for x in mine)
        and all("GSP" in x and "KORA" not in x for x in other),
    )
    one.process.kill()
    one.process.wait(20)
    again = Stdio("--repository", str(kora))
    check(
        rows,
        "déconnexion d'un client sans effet sur l'autre, puis reconnexion",
        "GSP-PRIVE" in json.dumps(two.tool("git_log", repo_path=str(gsp)))
        and "KORA-PRIVE" in json.dumps(again.tool("git_log", repo_path=str(kora))),
    )
    two.close()
    again.close()
    return rows


def http_isolation(folder):
    rows = []
    kora, gsp = folder / "kora", folder / "gsp"
    process, port = http_server("--repository", str(kora))
    try:
        one, two = Http(port), Http(port)
        check(
            rows,
            "deux sessions distinctes",
            one.open()[0] == two.open()[0] == 200 and one.session != two.session,
        )
        crossed = json.dumps(one.tool("git_log", repo_path=str(gsp))[1])
        check(rows, "projet voisin refusé", '"isError": true' in crossed and "GSP-PRIVE" not in crossed)
        ghost = Http(port)
        ghost.session = "0" * 32
        check(rows, "session inventée refusée (404)", ghost.request("tools/list", {})[0] == 404)
        check(
            rows,
            "origine web étrangère refusée (403)",
            Http(port).request("initialize", INIT, Origin="https://exemple.invalid")[0] == 403,
        )
        with ThreadPoolExecutor(8) as pool:
            answers = list(
                pool.map(
                    lambda i: (one, two)[i % 2].send(
                        {
                            "jsonrpc": "2.0",
                            "id": 1000 + i,
                            "method": "tools/call",
                            "params": {"name": "git_status", "arguments": {"repo_path": str(kora)}},
                        }
                    ),
                    range(40),
                )
            )
        check(
            rows,
            "40 requêtes concurrentes appariées",
            all(x[0] == 200 and x[1]["id"] == 1000 + i for i, x in enumerate(answers)),
        )
        one.send(None, method="DELETE")
        check(
            rows,
            "session fermée inutilisable, l'autre intacte",
            one.request("tools/list", {})[0] == 404 and two.request("tools/list", {})[0] == 200,
        )
        one.session = None
        check(rows, "reconnexion", one.open()[0] == 200)
        stranger = Http(port)
        stranger.session = two.session
        # Constat, pas une protection : sans authentification, connaître l'identifiant suffit.
        check(
            rows,
            "constat : sans authentification, une session connue est réutilisable",
            stranger.request("tools/list", {})[0] == 200,
        )
    finally:
        process.terminate()
        process.wait(20)
    return rows


def authenticated_server(port):
    """Serveur interne de démonstration : jetons du SDK, contexte et écritures par SessionStore."""
    import uvicorn
    from mcp.server.auth.middleware.auth_context import get_access_token
    from mcp.server.auth.provider import AccessToken
    from mcp.server.auth.settings import AuthSettings
    from mcp.server.mcpserver import MCPServer

    users = {"jeton-factice-anne": "anne", "jeton-factice-bob": "bob"}

    class Verifier:
        async def verify_token(self, token):
            return AccessToken(token=token, client_id=users[token], scopes=[]) if token in users else None

    store, notes = SessionStore(ttl=60, idle=30), []
    server = MCPServer(
        "labo-dsig",
        token_verifier=Verifier(),
        auth=AuthSettings(
            issuer_url=f"http://127.0.0.1:{port}", resource_server_url=f"http://127.0.0.1:{port}/mcp"
        ),
    )

    def owner():
        return Owner(get_access_token().client_id, "labo", "client")

    @server.tool()
    def ouvrir() -> str:
        return store.open(owner(), Policy(frozenset({"lire"}), frozenset({"noter"})))

    @server.tool()
    def noter(poignee: str, texte: str, cle: str, confirme: bool = False) -> str:
        def action():
            notes.append(texte)
            store.context(poignee, owner()).setdefault("notes", []).append(texte)
            return f"total {len(notes)}"

        try:
            return store.call(poignee, owner(), "noter", action, confirmed=confirme, key=cle)
        except (Refused, PermissionError) as error:
            return f"REFUS {error}"

    @server.tool()
    def lire(poignee: str) -> str:
        try:
            return store.call(
                poignee, owner(), "lire", lambda: json.dumps(store.context(poignee, owner()).get("notes", []))
            )
        except (Refused, PermissionError) as error:
            return f"REFUS {error}"

    uvicorn.run(
        server.streamable_http_app(host="127.0.0.1", session_idle_timeout=2),
        host="127.0.0.1",
        port=port,
        log_level="error",
    )


def authenticated(_folder):
    rows, port = [], free_port()
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-B", "-m", "devsec.mcp_lab", "--serveur", str(port)],
        cwd=Path(__file__).resolve().parents[1],
    )
    try:
        wait_port(port)
        anne, bob = (Http(port, {"Authorization": f"Bearer jeton-factice-{x}"}) for x in ("anne", "bob"))
        check(
            rows,
            "sans jeton ou jeton inconnu : 401",
            Http(port).open()[0] == 401 and Http(port, {"Authorization": "Bearer inconnu"}).open()[0] == 401,
        )
        check(rows, "deux utilisateurs authentifiés", anne.open()[0] == bob.open()[0] == 200)

        def text(answer):
            return answer[1]["result"]["content"][0]["text"]

        thief = Http(port, bob.headers)
        thief.session = anne.session
        check(
            rows,
            "session de transport d'un autre utilisateur : 404",
            thief.request("tools/list", {})[0] == 404,
        )
        handle = text(anne.tool("ouvrir"))
        write = {"poignee": handle, "texte": "note privée", "cle": "k1", "confirme": True}
        check(
            rows,
            "écriture non confirmée refusée",
            text(anne.tool("noter", **write | {"confirme": False})).startswith("REFUS"),
        )
        with ThreadPoolExecutor(5) as pool:
            totals = set(
                pool.map(
                    lambda i: text(
                        anne.send(
                            {
                                "jsonrpc": "2.0",
                                "id": 500 + i,
                                "method": "tools/call",
                                "params": {"name": "noter", "arguments": write},
                            }
                        )
                    ),
                    range(5),
                )
            )
        check(rows, "écriture répétée 5 fois, exécutée une fois", totals == {"total 1"})
        check(
            rows,
            "contexte lu par son propriétaire seul",
            "note privée" in json.loads(text(anne.tool("lire", poignee=handle)))
            and text(bob.tool("lire", poignee=handle)) == "REFUS session refusée",
        )
        time.sleep(4)
        check(
            rows,
            "session inactive expirée (404), reconnexion possible",
            anne.request("tools/list", {})[0] == 404,
        )
        anne.session = None
        check(rows, "reconnexion après expiration", anne.open()[0] == 200)
    finally:
        process.terminate()
        process.wait(20)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serveur", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--attendu", choices=["corrige", "vulnerable"], default="corrige")
    args = parser.parse_args(argv)
    if args.serveur:
        authenticated_server(args.serveur)
        return 0
    if not network_is_closed():
        print(
            "REFUS : lancer le laboratoire sans réseau externe (bwrap --unshare-net ou unshare -n)",
            file=sys.stderr,
        )
        return 2
    report = {
        "versions": {x: version(x) for x in ("mcp-server-git", "mcp", "gitpython")},
        "python": sys.version.split()[0],
        "git": subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip(),  # noqa: S607
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name).resolve()
        config = folder / "gitconfig"
        config.write_text(
            '[user]\nname=t\nemail=t@example.invalid\n[protocol "file"]\nallow=always\n'
            "[credential]\nhelper=\n",
            encoding="utf-8",
        )
        os.environ |= {
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        os.environ.pop("GIT_ASKPASS", None)
        os.environ.pop("SSH_ASKPASS", None)
        report["ghsa"] = ghsa(folder, args.attendu == "vulnerable")
        if args.attendu == "corrige":
            report |= {
                "stdio": stdio_isolation(folder),
                "http": http_isolation(folder),
                "authentifie": authenticated(folder),
            }
    good = all(x["ok"] for k in ("ghsa", "stdio", "http", "authentifie") for x in report.get(k, []))
    text = json.dumps(report | {"statut": "PASS" if good else "FAIL"}, ensure_ascii=False, indent=1)
    print(re.sub(re.escape(TOKEN), "[JETON FACTICE]", text))
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
