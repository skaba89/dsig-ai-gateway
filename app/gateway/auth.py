"""API key authentication.

Two on-disk formats are accepted so that keys already issued by V0.1 keep
working (secrets are preserved, never regenerated):

* legacy V0.1:  {"kora-finance": "<plaintext key>", ...}
  -> tenant = app = name, scopes = {"chat"}
* v2 (preferred, scripts/keys.py): {"version": 2, "credentials": [
     {"id": "...", "tenant": "...", "app": "...", "scopes": [...],
      "sha256": "<hex digest of the key>", "disabled": false,
      "expires_at": <epoch, optionnel>}]}

V13 : une clé remplacée par ``keys.py rotate`` reste valide jusqu'à
``expires_at`` (période de grâce), puis est refusée sans redémarrage.

Keys are compared on their SHA-256 digest with a constant-time comparison.
The file is re-read when its mtime changes, so revocation needs no restart.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .contracts import Principal


class AuthError(Exception):
    pass


def digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Entry:
    sha256: str
    principal: Principal
    expires_at: float | None = None

    def active(self, now: float) -> bool:
        return self.expires_at is None or now < self.expires_at


def _read_entries(data: object) -> list[_Entry]:
    if not isinstance(data, dict):
        raise ValueError("keys file must be a JSON object")
    entries: list[_Entry] = []
    if data.get("version") == 2:
        for c in data.get("credentials", []):
            if c.get("disabled"):
                continue
            raw_expiry = c.get("expires_at")
            expiry = None
            if raw_expiry is not None:
                if isinstance(raw_expiry, bool):
                    raise ValueError("invalid credential expiry")
                expiry = float(raw_expiry)
                if not math.isfinite(expiry):
                    raise ValueError("invalid credential expiry")
            entries.append(
                _Entry(
                    sha256=str(c["sha256"]).lower(),
                    principal=Principal(
                        credential_id=c["id"],
                        tenant=c["tenant"],
                        app=c.get("app", c["tenant"]),
                        scopes=frozenset(c.get("scopes", ["chat"])),
                    ),
                    expires_at=expiry,
                )
            )
        return entries
    for name, key in data.items():
        if not isinstance(key, str) or len(key) < 32:
            raise ValueError(f"legacy key {name!r} is missing or too short")
        entries.append(
            _Entry(
                sha256=digest(key),
                principal=Principal(
                    credential_id=name, tenant=name, app=name, scopes=frozenset({"chat"})
                ),
            )
        )
    return entries


def _parse(data: object) -> list[_Entry]:
    entries = _read_entries(data)
    if len({entry.sha256 for entry in entries}) != len(entries):
        raise ValueError("duplicate key digest")
    if len({entry.principal.credential_id for entry in entries}) != len(entries):
        raise ValueError("duplicate credential id")
    return entries


class KeyStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._mtime: float | None = None
        self._entries: list[_Entry] = []
        self._lock = threading.Lock()

    def _load(self) -> list[_Entry]:
        try:
            mtime = self._path.stat().st_mtime
        except OSError as exc:
            raise AuthError("key store unavailable") from exc
        with self._lock:
            if mtime != self._mtime:
                try:
                    raw = self._path.read_text("utf-8")
                except OSError as exc:  # fichier retiré entre stat() et lecture : même refus
                    raise AuthError("key store unavailable") from exc
                self._entries = _parse(json.loads(raw))
                self._mtime = mtime
            return self._entries

    def check(self) -> int:
        """Load the file and return the number of active credentials."""
        now = time.time()
        return sum(e.active(now) for e in self._load())

    def credentials(self, tenant: str) -> list[tuple[Principal, float | None]]:
        """Clés chargées du tenant (V21, lecture d'administration). Jamais l'empreinte."""
        return [(e.principal, e.expires_at) for e in self._load() if e.principal.tenant == tenant]

    def authenticate(self, authorization: str | None) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthError("missing bearer token")
        presented = digest(authorization[7:].strip())
        match: _Entry | None = None
        # Compare against every entry to keep timing independent of position.
        for entry in self._load():
            if hmac.compare_digest(presented, entry.sha256):
                match = entry
        if match is None or not match.active(time.time()):
            raise AuthError("invalid token")
        return match.principal
