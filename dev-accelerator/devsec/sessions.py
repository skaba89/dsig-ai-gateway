"""Isolation MCP : audit des transports déclarés et contextes liés à un utilisateur, un projet et un agent.

La spécification 2026-07-28 retire les sessions du protocole : posséder un identifiant n'authentifie jamais.
SessionStore sert donc aux futurs serveurs internes DSIG. Il ne remplace pas l'authentification du transport.
"""

import argparse
import json
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from . import configs
from .redact import redact, redact_obj

BLOCK, REVIEW = "bloquant", "a_verifier"
_REFERENCE = re.compile(r"(?:Bearer |Basic )?\$\{(?:env:)?[A-Za-z_]\w*(?::-)?\}\Z")
_READ_ONLY = {"--read-only", "--readonly", "--allow-read"}
_ALL_INTERFACES = ("0.0.0.0", "::")  # noqa: S104 - valeurs refusées


def audit_server(server):
    """(gravité, motif) d'un serveur déclaré."""
    raw = server.raw
    env, args = raw.get("env") or {}, [str(x) for x in raw.get("args") or []]
    headers = {**(raw.get("headers") or {}), **(raw.get("http_headers") or {})}
    if server.transport == "inconnu":
        yield BLOCK, "transport indéterminé"
    if server.transport == "sse":
        yield REVIEW, "transport HTTP+SSE déprécié depuis 2025-03-26"
    if server.transport in ("http", "sse"):
        url = str(raw.get("url") or raw.get("serverUrl"))
        dynamic = any(
            raw.get(x)
            for x in (
                "bearer_token_env_var",
                "env_http_headers",
                "headersHelper",
                "http_headers_helper",
                "auth",
                "oauth",
            )
        )
        if not server.host:
            yield BLOCK, "URL illisible"
        elif not server.loopback:
            if not url.lower().startswith("https://"):
                yield BLOCK, "serveur distant sans TLS"
            if not (headers or dynamic):
                yield REVIEW, "serveur distant sans authentification déclarée"
        elif not (headers or dynamic):
            yield REVIEW, "écoute locale sans authentification : tout compte du poste peut l'appeler"
        if redact(url) != url:
            yield BLOCK, "secret dans l'URL"
    for name, value in [*headers.items(), *env.items()]:
        if not _REFERENCE.match(str(value)) and redact(f"{name}={value}") != f"{name}={value}":
            yield BLOCK, f"secret littéral dans {redact(str(name))}"
    if any(redact(x) != x for x in args) or redact(" ".join(args)) != " ".join(args):
        yield BLOCK, "secret dans les arguments"
    if str(env.get("HOST", "127.0.0.1")) not in configs.LOOPBACK or any(
        x.rpartition("=")[2] in _ALL_INTERFACES for x in args
    ):
        yield BLOCK, "écoute sur toutes les interfaces"
    if (
        server.package == "mcp-server-git"
        and server.transport == "stdio"
        and not any(x in ("-r", "--repository") or x.startswith("--repository=") for x in args)
    ):
        yield BLOCK, "aucun dépôt imposé : tous les dépôts du compte sont accessibles"
    if server.transport == "stdio" and raw.get("enabled_tools") is None and not _READ_ONLY & set(args):
        yield REVIEW, "outils non restreints par la configuration"


def audit(root, home=None, project_only=False):
    servers, problems = configs.discover(root, home, project_only)
    rows = [
        {
            "serveur": x.name,
            "assistant": x.agent,
            "portee": x.scope,
            "transport": x.transport,
            "constats": [{"gravite": level, "motif": reason} for level, reason in audit_server(x)],
        }
        for x in servers
    ]
    counts = {}
    for row in rows:
        counts[row["transport"]] = counts.get(row["transport"], 0) + 1
    blocked = bool(problems) or any(y["gravite"] == BLOCK for x in rows for y in x["constats"])
    return redact_obj(
        {"conforme": not blocked, "transports": counts, "serveurs": rows, "illisibles": problems}
    )


class Refused(PermissionError):
    """Refus volontairement uniforme : ne dit pas si la session existe."""

    def __init__(self):
        super().__init__("session refusée")


@dataclass(frozen=True)
class Owner:
    """Identité établie par le transport, jamais fournie par le client dans l'appel."""

    user: str
    project: str
    agent: str

    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() for x in (self.user, self.project, self.agent)):
            raise ValueError("identité incomplète")


@dataclass(frozen=True)
class Policy:
    """Lecture seule par défaut : outils et dossiers explicitement autorisés."""

    read: frozenset = frozenset()
    write: frozenset = frozenset()
    roots: tuple = ()

    def check(self, tool, path=None, confirmed=False):
        if tool not in self.read and not (tool in self.write and confirmed is True):
            raise PermissionError("outil non autorisé ou écriture non confirmée")
        if path is not None:
            real = Path(path).resolve()  # suit les liens avant de comparer
            if not any(real.is_relative_to(Path(x).resolve()) for x in self.roots):
                raise PermissionError("chemin hors du projet")


@dataclass
class _Session:
    owner: Owner
    policy: Policy
    created: float
    used: float
    data: dict = field(default_factory=dict)
    writes: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


class SessionStore:
    """Contextes isolés, à durée et inactivité bornées. Seule l'empreinte de l'identifiant est gardée."""

    def __init__(self, ttl=3600, idle=900, limit=100, clock=time.monotonic):
        if min(ttl, idle, limit) <= 0:
            raise ValueError("durées et limite strictement positives")
        self.ttl, self.idle, self.limit, self.clock = ttl, idle, limit, clock
        self._sessions, self._lock = {}, threading.Lock()

    @staticmethod
    def _key(handle):
        return sha256(handle.encode("utf-8", "surrogatepass")).digest()

    def _purge(self, now):
        for key in [
            k for k, x in self._sessions.items() if now - x.created >= self.ttl or now - x.used >= self.idle
        ]:
            self._clear(self._sessions.pop(key))

    @staticmethod
    def _clear(session):
        session.data.clear()
        session.writes.clear()

    def open(self, owner, policy=None):
        now = self.clock()
        with self._lock:
            self._purge(now)
            if len(self._sessions) >= self.limit:
                raise RuntimeError("trop de sessions ouvertes")
            handle = secrets.token_urlsafe(32)
            self._sessions[self._key(handle)] = _Session(owner, policy or Policy(), now, now)
            return handle

    def _get(self, handle, owner):
        now = self.clock()
        with self._lock:
            self._purge(now)
            session = self._sessions.get(self._key(handle)) if isinstance(handle, str) else None
            # Un identifiant volé ne sert à rien sans la même identité authentifiée.
            if session is None or session.owner != owner:
                raise Refused
            session.used = now
            return session

    def context(self, handle, owner):
        """Données propres à la session."""
        return self._get(handle, owner).data

    def call(self, handle, owner, tool, action, path=None, confirmed=False, key=None):
        """Exécute action() après contrôle. Une écriture porte une clé et n'est jamais rejouée."""
        session = self._get(handle, owner)
        session.policy.check(tool, path, confirmed)
        if tool in session.policy.read:
            return action()
        if not key:
            raise ValueError("clé d'idempotence requise pour écrire")
        with session.lock:
            if key in session.writes:
                previous, result = session.writes[key]
                if previous != (tool, str(path)):
                    raise ValueError("clé déjà utilisée pour une autre écriture")
                if result is None:
                    raise RuntimeError(
                        "écriture précédente au résultat inconnu : vérifier avant de recommencer"
                    )
                return result[0]
            session.writes[key] = ((tool, str(path)), None)  # reste si action() échoue en cours de route
            result = action()
            session.writes[key] = ((tool, str(path)), (result,))
            return result

    def close(self, handle, owner):
        session = self._get(handle, owner)
        with self._lock:
            self._sessions.pop(self._key(handle), None)
        self._clear(session)

    def __len__(self):
        with self._lock:
            self._purge(self.clock())
            return len(self._sessions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--projet", action="store_true", help="ignorer les configurations de l'utilisateur")
    args = parser.parse_args(argv)
    report = audit(args.root, project_only=args.projet)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return int(not report["conforme"])


if __name__ == "__main__":
    sys.exit(main())
