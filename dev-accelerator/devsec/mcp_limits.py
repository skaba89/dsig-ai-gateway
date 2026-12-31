"""Limites de ressources des serveurs MCP HTTP internes DSIG, sous forme d'enveloppe ASGI sans dépendance.

    application = Protect(serveur.streamable_http_app(), Limits(), identity=...)

Sont refusés avant d'atteindre le serveur : corps trop grand ou trop lent, lot JSON-RPC, JSON trop imbriqué,
appels simultanés en trop. L'enveloppe n'authentifie personne et ses compteurs sont propres à un processus.
"""

import asyncio
import json
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, fields

MAX_BATCH = 100  # plafond retenu par le SDK TypeScript corrigé, GHSA-f897-62hf-6gxq


@dataclass(frozen=True)
class Limits:
    body: int = 1_000_000  # octets
    body_seconds: float = 10  # pour recevoir tout le corps
    batch: int = 0  # 0 : tout lot refusé, le protocole les a retirés en 2025-06-18
    depth: int = 64
    response: int = 4_000_000  # octets, hors flux GET
    call_seconds: float = 60  # hors flux GET
    calls: int = 16
    calls_per_client: int = 4
    streams: int = 32  # flux GET ouverts
    streams_per_client: int = 8

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            kinds = (int, float) if item.name.endswith("_seconds") else (int,)
            least = 0 if item.name == "batch" else 1e-3
            if isinstance(value, bool) or not isinstance(value, kinds) or not least <= value < float("inf"):
                raise ValueError(f"limite invalide : {item.name}")
        if self.batch > MAX_BATCH:
            raise ValueError(f"un lot ne dépasse jamais {MAX_BATCH} messages")
        if self.calls_per_client > self.calls or self.streams_per_client > self.streams:
            raise ValueError("la part d'un client dépasse le total")


class Refusal(Exception):
    """Refus à renvoyer tel quel. Le motif ne cite jamais le contenu reçu."""

    def __init__(self, status, reason, retry=None):
        super().__init__(reason)
        self.status, self.reason, self.retry = status, reason, retry


def check_message(body, limits):
    """Nombre de messages JSON-RPC du corps, ou Refusal."""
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
    return len(data) if isinstance(data, list) else 1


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
    """Relaie la réponse en comptant ses octets. Le début est retenu jusqu'au premier morceau du corps."""

    def __init__(self, send, limit):
        self.send, self.limit = send, limit
        self.size, self.start, self.started, self.exceeded = 0, None, False, False

    async def __call__(self, event):
        if event["type"] == "http.response.start":
            self.start = event
            return
        self.size += len(event.get("body", b""))
        if self.exceeded or self.size > self.limit:
            self.exceeded = True
            raise RuntimeError("réponse trop grande")
        if self.start:
            start, self.start, self.started = self.start, None, True
            await self.send(start)
        await self.send(event)


class Protect:
    """Enveloppe ASGI. identity(scope) rend le client à compter, par défaut son adresse.

    Derrière un mandataire, toutes les adresses sont celles du mandataire : fournir identity.
    """

    def __init__(self, app, limits=None, identity=None):
        self.app, self.limits = app, limits or Limits()
        self.identity = identity or (lambda scope: (scope.get("client") or ("inconnu",))[0])
        self.active = {"appel": Counter(), "flux": Counter()}

    @contextmanager
    def _slot(self, kind, client):
        """Une place, sans file d'attente : attendre garderait la mémoire occupée."""
        total, share = (
            (self.limits.calls, self.limits.calls_per_client)
            if kind == "appel"
            else (self.limits.streams, self.limits.streams_per_client)
        )
        table = self.active[kind]
        if table[client] >= share:
            raise Refusal(429, "trop d'appels simultanés pour ce client", retry=1)
        if sum(table.values()) >= total:
            raise Refusal(503, "serveur occupé", retry=1)
        table[client] += 1
        try:
            yield
        finally:
            table[client] -= 1
            if not table[client]:
                del table[client]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":  # MCP n'emploie pas WebSocket
            return await send({"type": "websocket.close", "code": 1008})
        try:
            if scope["method"] == "GET":
                with self._slot("flux", self.identity(scope)):
                    return await self.app(scope, receive, send)
            with self._slot("appel", self.identity(scope)):
                await self._call(scope, receive, send)
        except Refusal as refusal:
            await _refuse(scope, send, refusal)

    async def _call(self, scope, receive, send):
        body = await read_body(scope, receive, self.limits)
        if body is None:
            return
        form = [x.partition(b";")[0].strip().lower() for x in _header(scope["headers"], b"content-type")]
        if body and form != [b"application/x-www-form-urlencoded"]:  # échange de jetons OAuth
            check_message(body, self.limits)
        pending = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return pending.pop() if pending else await receive()

        reply = _Reply(send, self.limits.response)
        try:
            await asyncio.wait_for(self.app(scope, replay, reply), self.limits.call_seconds)
        except asyncio.TimeoutError:  # noqa: UP041
            if not reply.started:
                raise Refusal(504, "appel trop long") from None
        except Exception:
            if not reply.exceeded:
                raise
        # Réponse déjà commencée : la laisser incomplète fait fermer la connexion par le serveur HTTP.
        if reply.exceeded and not reply.started:
            raise Refusal(500, "réponse trop grande")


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
