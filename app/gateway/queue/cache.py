"""Cache securise par tenant (V04).

- la cle inclut le tenant et un condense SHA-256 de l'entree : un tenant ne
  peut ni lire ni deviner l'entree d'un autre ;
- TTL obligatoire et borne ; taille de valeur bornee ;
- la valeur est authentifiee (HMAC) : une valeur alteree dans Valkey est
  ignoree au lieu d'etre servie ;
- aucune donnee n'est mise en cache sans namespace explicite.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from redis import Redis

MAX_TTL_S = 7 * 86_400
MAX_VALUE_BYTES = 256 * 1024


class TenantCache:
    def __init__(self, redis: Redis, secret: bytes, prefix: str = "dsig:cache:") -> None:
        if len(secret) < 32:
            raise ValueError("cache secret must be >= 32 bytes")
        self.r = redis
        self.secret = secret
        self.p = prefix

    def _tenant_prefix(self, tenant: str) -> str:
        if not tenant.strip() or ":" in tenant or any(c in self.p + tenant for c in "*?[]\\"):
            raise ValueError("invalid cache scope")
        return f"{self.p}{tenant}:"

    def _key(self, tenant: str, namespace: str, material: str) -> str:
        if not namespace.isidentifier():
            raise ValueError("namespace must be an identifier")
        digest = hashlib.sha256(f"{tenant}\x00{namespace}\x00{material}".encode()).hexdigest()
        return f"{self._tenant_prefix(tenant)}{namespace}:{digest}"

    def _sign(self, key: str, body: bytes) -> str:
        return hmac.new(self.secret, key.encode() + b"\x00" + body, hashlib.sha256).hexdigest()

    def set(self, tenant: str, namespace: str, material: str, value: Any, ttl_s: int) -> bool:
        if not 1 <= ttl_s <= MAX_TTL_S:
            raise ValueError("ttl out of bounds")
        key = self._key(tenant, namespace, material)
        body = json.dumps(value, separators=(",", ":")).encode()
        if len(body) > MAX_VALUE_BYTES:
            return False
        self.r.set(key, self._sign(key, body).encode() + b"." + body, ex=ttl_s)
        return True

    def get(self, tenant: str, namespace: str, material: str) -> Any | None:
        key = self._key(tenant, namespace, material)
        raw = self.r.get(key)
        if raw is None:
            return None
        sig, _, body = raw.partition(b".")
        if len(body) > MAX_VALUE_BYTES or not hmac.compare_digest(sig, self._sign(key, body).encode()):
            self.r.delete(key)
            return None
        return json.loads(body)

    def purge_tenant(self, tenant: str) -> int:
        n = 0
        for key in self.r.scan_iter(match=self._tenant_prefix(tenant) + "*", count=500):
            n += self.r.delete(key)
        return n
