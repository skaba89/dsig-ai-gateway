"""Limites de ressources des serveurs MCP HTTP internes DSIG, sous forme d'enveloppe ASGI sans dépendance.

    application = Protect(serveur.streamable_http_app(), Limits(), identity=...)

Sont refusés avant d'atteindre le serveur : corps trop grand ou trop lent, lot JSON-RPC, JSON trop imbriqué,
appels simultanés en trop. L'enveloppe n'authentifie personne et ses compteurs sont propres à un processus.
"""

import asyncio
import inspect
import json
from collections import Counter
from dataclasses import dataclass, fields

CALL, STREAM, CONTROL, RECEPTION = "appel", "flux", "controle", "reception"
CHUNK = 65_536
MAX_BATCH = 100  # plafond retenu par le SDK TypeScript corrigé, GHSA-f897-62hf-6gxq


@dataclass(frozen=True)
class Limits:
    body: int = 1_000_000  # octets
    body_seconds: float = 10  # pour recevoir tout le corps
    batch: int = 0  # 0 : tout lot refusé, le protocole les a retirés en 2025-06-18
    depth: int = 64
    containers: int = 50_000  # crochets et accolades ouvrants, y compris dans les textes
    response: int = 4_000_000  # octets, hors flux
    call_seconds: float = 60  # hors flux
    calls: int = 16
    calls_per_client: int = 4
    streams: int = 32  # flux GET et subscriptions/listen
    streams_per_client: int = 8
    # Deux compteurs de même taille : corps en cours de réception, puis messages de contrôle.
    # Séparés des appels, sinon un client ne pourrait ni annuler ses appels ni leur répondre.
    others: int = 32
    others_per_client: int = 8

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            kinds = (int, float) if item.name.endswith("_seconds") else (int,)
            least = 0 if item.name == "batch" else 1e-3
            if isinstance(value, bool) or not isinstance(value, kinds) or not least <= value < float("inf"):
                raise ValueError(f"limite invalide : {item.name}")
        if self.batch > MAX_BATCH:
            raise ValueError(f"un lot ne dépasse jamais {MAX_BATCH} messages")
        for name in ("calls", "streams", "others"):
            if getattr(self, f"{name}_per_client") > getattr(self, name):
                raise ValueError("la part d'un client dépasse le total")
        if self.batch > self.calls_per_client:
            raise ValueError("un lot plein dépasserait toujours la part d'un client")


class Refusal(Exception):
    """Refus à renvoyer tel quel. Le motif ne cite jamais le contenu reçu."""

    def __init__(self, status, reason, retry=None):
        super().__init__(reason)
        self.status, self.reason, self.retry = status, reason, retry


def check_message(body, limits):
    """(compteur, nombre de places) du corps JSON, ou Refusal."""
    if body.count(b"[") + body.count(b"{") > limits.containers:  # avant l'analyse, qui bloquerait le serveur
        raise Refusal(400, "message trop complexe")
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Refusal(400, "message illisible") from None
    if isinstance(data, list):
        if not limits.batch:
            raise Refusal(400, "lots JSON-RPC refusés")
        if not 1 <= len(data) <= limits.batch:
            raise Refusal(400, "lot JSON-RPC vide ou trop long")
    level, depth = [data], 0
    while level := [x for x in level if isinstance(x, (dict, list))]:
        depth += 1
        if depth > limits.depth:
            raise Refusal(400, "message trop imbriqué")
        level = [y for x in level for y in (x.values() if isinstance(x, dict) else x)]
    messages = data if isinstance(data, list) else [data]
    # Un appel porte une méthode et un identifiant ; sinon notification ou réponse du client.
    calls = sum(not isinstance(x, dict) or ("method" in x) == ("id" in x) for x in messages)
    if isinstance(data, dict) and calls and data.get("method") == "subscriptions/listen":
        return STREAM, 1
    return (CALL, calls) if calls else (CONTROL, 1)


async def read_body(scope, receive, limits):
    """Corps complet, sans jamais garder plus que la limite. None si le client est parti."""
    declared = _header(scope["headers"], b"content-length")
    if len(declared) > 1 or any(not x.isdigit() for x in declared):
        raise Refusal(400, "longueur annoncée invalide")
    # La comparaison par nombre de chiffres évite de convertir un nombre démesuré.
    if declared and (len(declared[0].lstrip(b"0")) > 18 or int(declared[0]) > limits.body):
        raise Refusal(413, "requête trop grande")
    if any(x.strip().lower() != b"identity" for x in _header(scope["headers"], b"content-encoding")):
        raise Refusal(415, "corps compressé refusé")

    async def collect():
        data = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return None
            data += event.get("body", b"")
            if len(data) > limits.body:
                raise Refusal(413, "requête trop grande")
            if not event.get("more_body"):
                return bytes(data)

    try:
        return await asyncio.wait_for(collect(), limits.body_seconds)
    except asyncio.TimeoutError:  # noqa: UP041 - distinct de TimeoutError sous Python 3.10
        raise Refusal(408, "corps reçu trop lentement") from None


def _header(headers, name):
    return [value for key, value in headers if key.lower() == name]


class _Reply:
    """Relaie la réponse en comptant ses octets, par morceaux pour que le serveur HTTP freine l'envoi.

    Hors flux SSE, le début attend le premier morceau : un refus propre reste ainsi possible.
    """

    def __init__(self, send, limit):
        self.send, self.limit = send, limit
        self.size, self.start, self.started, self.exceeded, self.closed = 0, None, False, False, False

    async def _begin(self):
        start, self.start, self.started = self.start, None, True
        await self.send(start)

    async def __call__(self, event):
        if self.closed:
            raise RuntimeError("appel abandonné")
        if event["type"] == "http.response.start":
            self.start = event
            if any(x.startswith(b"text/event-stream") for x in _header(event["headers"], b"content-type")):
                await self._begin()
            return
        body = event.get("body", b"")
        self.size += len(body)
        if self.exceeded or self.size > self.limit:
            self.exceeded = True
            raise RuntimeError("réponse trop grande")
        if self.start:
            await self._begin()
        while len(body) > CHUNK:
            await self.send({"type": "http.response.body", "body": body[:CHUNK], "more_body": True})
            body = body[CHUNK:]
        await self.send({**event, "body": body})


class Protect:
    """Enveloppe ASGI. identity(scope), synchrone ou non, nomme le client à compter (défaut : adresse)."""

    def __init__(self, app, limits=None, identity=None):
        self.app, self.limits = app, limits or Limits()
        self.identity = identity or (lambda scope: (scope.get("client") or ("inconnu",))[0])
        self.active = {x: Counter() for x in (CALL, STREAM, CONTROL, RECEPTION)}
        self._tasks = set()

    def _take(self, kind, client, places=1):
        """Prend des places et rend la fonction qui les libère. Sans file : attendre occuperait la mémoire."""
        name = {CALL: "calls", STREAM: "streams"}.get(kind, "others")
        table = self.active[kind]
        if table[client] + places > getattr(self.limits, f"{name}_per_client"):
            raise Refusal(429, "trop de requêtes simultanées pour ce client", retry=1)
        if sum(table.values()) + places > getattr(self.limits, name):
            raise Refusal(503, "serveur occupé", retry=1)
        table[client] += places

        def release(_=None):
            table[client] -= places
            if not table[client]:
                del table[client]

        return release

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":  # MCP n'emploie pas WebSocket
            return await send({"type": "websocket.close", "code": 1008})
        try:
            client = self.identity(scope)
            if inspect.isawaitable(client):
                client = await client
            await self._serve(scope, receive, send, client)
        except Refusal as refusal:
            await _refuse(scope, send, refusal)

    async def _serve(self, scope, receive, send, client):
        release = self._take(RECEPTION, client)
        try:
            body = await read_body(scope, receive, self.limits)
        finally:
            release()
        if body is None:
            return
        kind, places = self._classify(scope, body)
        release = self._take(kind, client, places)
        pending = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return pending.pop() if pending else await receive()

        stream = kind == STREAM
        reply = _Reply(send, float("inf") if stream else self.limits.response)
        # Sans extensions, l'application ne peut pas envoyer un fichier hors du décompte.
        task = asyncio.ensure_future(self.app({**scope, "extensions": {}}, replay, reply))
        self._tasks.add(task)
        # Les places restent prises tant que l'application tourne, même abandonnée : sinon les outils
        # synchrones, que rien n'interrompt, s'accumuleraient.
        task.add_done_callback(release)
        task.add_done_callback(self._tasks.discard)
        try:
            done, _ = await asyncio.wait({task}, timeout=None if stream else self.limits.call_seconds)
        finally:
            if not task.done():
                reply.closed = True
                task.add_done_callback(lambda x: x.cancelled() or x.exception())
                task.cancel()
        # Réponse déjà commencée : la laisser incomplète fait fermer la connexion par le serveur HTTP.
        if not done:
            if not reply.started:
                raise Refusal(504, "appel trop long")
        elif not reply.exceeded:
            task.result()
        else:
            task.cancelled() or task.exception()
            if not reply.started:
                raise Refusal(500, "réponse trop grande")

    def _classify(self, scope, body):
        head = scope["headers"]
        if scope["method"] == "GET":
            wanted = b",".join(_header(head, b"accept")).lower()
            return (STREAM if b"text/event-stream" in wanted else CONTROL), 1
        if scope["method"] != "POST":
            return CONTROL, 1
        form = [x.partition(b";")[0].strip().lower() for x in _header(head, b"content-type")]
        if not body or form == [b"application/x-www-form-urlencoded"]:  # échange de jetons OAuth
            return CALL, 1
        return check_message(body, self.limits)


async def _refuse(scope, send, refusal):
    error = {"code": -32600 if refusal.status < 500 else -32603, "message": refusal.reason}
    body = json.dumps({"jsonrpc": "2.0", "id": None, "error": error}, ensure_ascii=False).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    if scope.get("http_version", "1.1").startswith("1"):  # en-tête interdit en HTTP/2
        headers.append((b"connection", b"close"))  # le reste du corps n'est pas lu
    if refusal.retry:
        headers.append((b"retry-after", str(refusal.retry).encode()))
    await send({"type": "http.response.start", "status": refusal.status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
