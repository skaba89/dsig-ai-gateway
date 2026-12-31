"""Garde d'autorisation des serveurs MCP HTTP internes DSIG. Aucun serveur n'est démarré par ce module.

Suit la spécification d'autorisation MCP : jeton dans l'en-tête seulement, émis pour ce serveur (audience),
401 avec WWW-Authenticate, 403 si le droit manque, Origin contrôlé. La signature du jeton est vérifiée par la
bibliothèque du fournisseur d'identité, passée en paramètre : ce module n'implémente aucune cryptographie.
"""

import hashlib
import json
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from .sessions import Owner

READ, WRITE = "lecture", "ecriture"
# Méthodes du protocole qui ne modifient rien : la portée de base suffit. tools/call suit ses propres règles.
_METHODS = set(
    "initialize ping tools/list tools/call resources/list resources/read resources/templates/list "
    "resources/subscribe resources/unsubscribe prompts/list prompts/get completion/complete "
    "logging/setLevel".split()
)


class Denied(PermissionError):
    """Refus à renvoyer tel quel : statut HTTP, en-têtes et motif générique, sans donnée du jeton."""

    def __init__(self, status, reason, headers=None):
        super().__init__(reason)
        self.status, self.reason, self.headers = status, reason, headers or {}


@dataclass(frozen=True)
class Rules:
    issuer: str
    audience: str
    metadata: str  # URL des métadonnées de la ressource protégée (RFC 9728)
    tools: dict  # outil : (READ ou WRITE, portée exigée)
    origins: frozenset = frozenset()
    base_scope: str = "mcp:read"
    max_body: int = 1_000_000
    max_age: int = 3600
    skew: int = 30
    calls: int = 60
    window: int = 60
    clients: int = 1000

    def __post_init__(self):
        if not (self.issuer and self.audience and self.metadata and self.base_scope):
            raise ValueError("émetteur, audience, métadonnées et portée obligatoires")
        for kind, scope in self.tools.values():
            if kind not in (READ, WRITE) or not scope:
                raise ValueError("chaque outil déclare lecture ou écriture et sa portée")
        writes = {scope for kind, scope in self.tools.values() if kind == WRITE}
        if writes & ({scope for kind, scope in self.tools.values() if kind == READ} | {self.base_scope}):
            raise ValueError("une portée d'écriture ne sert jamais à lire")


@dataclass
class Guard:
    """check() rend (identité, message) ou lève Denied. Tout doute est un refus."""

    rules: Rules
    verify: object  # jeton -> dictionnaire de revendications ; lève si la signature est fausse
    clock: object = time.time
    _accounts: OrderedDict = field(default_factory=OrderedDict)
    _failures: OrderedDict = field(default_factory=OrderedDict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _denied(self, status, error=None, reason="accès refusé", scope=None):
        text = f'Bearer resource_metadata="{self.rules.metadata}"'
        text += f', error="{error}"' if error else ""
        text += f', scope="{scope}"' if scope else ""
        return Denied(status, reason, {"WWW-Authenticate": text})

    def _limit(self, table, key):
        """Compteurs séparés : un trafic anonyme ne bloque pas un compte et n'efface pas son compteur."""
        now = self.clock()
        with self._lock:
            calls = [x for x in table.pop(key, []) if now - x < self.rules.window]
            allowed = len(calls) < self.rules.calls
            table[key] = calls + [now] if allowed else calls
            while len(table) > self.rules.clients:
                table.popitem(last=False)
        if not allowed:
            wait = max(1, math.ceil(self.rules.window - (now - calls[0])))
            raise Denied(429, "trop de requêtes", {"Retry-After": str(wait)})

    def _claims(self, token):
        try:
            claims = self.verify(token)
            now = self.clock()
            times = [claims["exp"], claims.get("nbf", 0), claims.get("iat", now)]
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in times):
                raise ValueError
            expires, start, issued = times
            audience = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
            valid = (
                claims["iss"] == self.rules.issuer
                and self.rules.audience in audience
                and now < expires <= now + self.rules.max_age + self.rules.skew
                and max(start, issued) <= now + self.rules.skew
                and isinstance(claims["sub"], str)
                and claims["sub"].strip()
            )
            scopes = claims.get("scope", "")
            scopes = set(scopes.split() if isinstance(scopes, str) else scopes)
        except Exception:  # noqa: BLE001 - la cause peut citer le jeton
            raise self._denied(401, "invalid_token", "jeton refusé") from None
        if not valid:
            raise self._denied(401, "invalid_token", "jeton refusé")
        return claims, scopes

    def check(self, method, path, headers, body=b"", peer="local", project="", agent=""):
        """headers : couples (nom, valeur) tels que reçus, pour voir les doublons.

        Le serveur traite le message rendu, jamais le corps brut : c'est ce message qui a été autorisé.
        """
        try:
            claims, scopes = self._identify(method, path, headers, body)
        except Denied:
            self._limit(self._failures, peer)  # seuls les échecs comptent pour l'adresse
            raise
        self._limit(self._accounts, hashlib.sha256(claims["sub"].encode()).digest())
        return self._authorize(method, body, claims, scopes, project, agent)

    def _identify(self, method, path, headers, body):
        if method not in ("POST", "GET", "DELETE"):
            raise Denied(405, "méthode refusée", {"Allow": "POST, GET, DELETE"})
        pairs = list(headers.items()) if hasattr(headers, "items") else list(headers)
        table = {}
        for name, value in pairs:
            table.setdefault(str(name).lower(), []).append(str(value))
        if len(body) > self.rules.max_body:
            raise Denied(413, "requête trop grande")
        origins = table.get("origin", [])
        if len(origins) > 1 or any(x not in self.rules.origins for x in origins):
            raise Denied(403, "origine refusée")
        query = {k.lower() for k, _ in parse_qsl(urlsplit(path).query, keep_blank_values=True)}
        if query & {"access_token", "token", "api_key", "apikey", "key"}:
            raise self._denied(400, "invalid_request", "jeton interdit dans l'URL")
        found = table.get("authorization", [])
        if not found:
            raise self._denied(401, reason="authentification requise", scope=self.rules.base_scope)
        kind, _, token = found[0].partition(" ")
        if len(found) != 1 or kind.lower() != "bearer" or not token.strip():
            raise self._denied(401, "invalid_token", "jeton refusé")
        return self._claims(token.strip())

    def _authorize(self, method, body, claims, scopes, project, agent):
        if self.rules.base_scope not in scopes:
            raise self._denied(403, "insufficient_scope", scope=self.rules.base_scope)
        # L'identité vient du jeton vérifié ; project et agent sont fixés par le serveur, pas par l'appelant.
        owner = Owner(claims["sub"], project or self.rules.audience, agent or str(claims.get("azp") or "mcp"))
        if method != "POST":
            return owner, None
        try:
            message = json.loads(body)
        except (ValueError, RecursionError):
            raise Denied(400, "message illisible") from None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise Denied(400, "un seul message JSON-RPC attendu")
        name = message.get("method")
        if name is None and ({"result", "error"} & message.keys()):
            return owner, message  # réponse du client à une demande du serveur
        if not isinstance(name, str) or not (name in _METHODS or name.startswith("notifications/")):
            raise Denied(403, "méthode MCP non déclarée")
        if name == "tools/call":
            params = message.get("params")
            name = params.get("name") if isinstance(params, dict) else None
            rule = self.rules.tools.get(name) if isinstance(name, str) else None
            if rule is None:
                raise Denied(403, "outil non déclaré")
            if rule[1] not in scopes:
                raise self._denied(403, "insufficient_scope", scope=rule[1])
        return owner, message
