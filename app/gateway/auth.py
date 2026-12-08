"""API key authentication.

Two on-disk formats are accepted so that keys already issued by V0.1 keep
working (secrets are preserved, never regenerated):

* legacy V0.1:  {"kora-finance": "<plaintext key>", ...}
  -> tenant = app = name, scopes = {"chat"}
* v2 (preferred, scripts/keys.py): {"version": 2, "credentials": [
     {"id": "...", "tenant": "...", "app": "...", "scopes": [...],
      "sha256": "<hex digest of the key>", "disabled": false}]}

Keys are compared on their SHA-256 digest with a constant-time comparison.
The file is re-read when its mtime changes, so revocation needs no restart.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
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


def _parse(data: object) -> list[_Entry]:
    if not isinstance(data, dict):
        raise ValueError("keys file must be a JSON object")
    entries: list[_Entry] = []
    if data.get("version") == 2:
        for c in data.get("credentials", []):
            if c.get("disabled"):
                continue
            entries.append(
                _Entry(
                    sha256=str(c["sha256"]).lower(),
                    principal=Principal(
                        credential_id=c["id"],
                        tenant=c["tenant"],
                        app=c.get("app", c["tenant"]),
                        scopes=frozenset(c.get("scopes", ["chat"])),
                    ),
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
                self._entries = _parse(json.loads(self._path.read_text("utf-8")))
                self._mtime = mtime
            return self._entries

    def check(self) -> int:
        """Load the file and return the number of active credentials."""
        return len(self._load())

    def authenticate(self, authorization: str | None) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthError("missing bearer token")
        presented = digest(authorization[7:].strip())
        match: Principal | None = None
        # Compare against every entry to keep timing independent of position.
        for entry in self._load():
            if hmac.compare_digest(presented, entry.sha256):
                match = entry.principal
        if match is None:
            raise AuthError("invalid token")
        return match
