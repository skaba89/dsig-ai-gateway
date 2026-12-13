"""Stockage documentaire en mémoire, compatible avec le contrat S3/MinIO (C13)."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit


class DocumentError(PermissionError):
    """Accès ou contenu documentaire refusé."""


Scanner = Callable[[bytes], str]


@dataclass
class StoredObject:
    tenant_id: str
    key: str
    versions: list[bytes] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)


class MemoryDocumentStore:
    def __init__(self, *, quota_bytes: int, signing_key: bytes, scanner: Scanner | None = None) -> None:
        if quota_bytes <= 0:
            raise ValueError("Le quota doit être positif.")
        self.quota_bytes = quota_bytes
        self.scanner = scanner or (lambda _body: "clean")
        self.signing_key = signing_key
        self._objects: dict[tuple[str, str], StoredObject] = {}
        self._usage: dict[str, int] = {}

    def put(
        self, *, actor_tenant: str, tenant_id: str, key: str, body: bytes,
        metadata: dict[str, str] | None = None,
    ) -> dict:
        self._authorize(actor_tenant, tenant_id)
        if self.scanner(body) != "clean":
            raise DocumentError("Objet refusé par le contrôle antivirus.")
        usage = self._usage.get(tenant_id, 0) + len(body)
        if usage > self.quota_bytes:
            raise DocumentError("Quota documentaire dépassé.")
        item = self._objects.setdefault((tenant_id, key), StoredObject(tenant_id, key))
        item.versions.append(body)
        item.metadata = metadata or {}
        self._usage[tenant_id] = usage
        return {"key": key, "version": len(item.versions), "sha256": hashlib.sha256(body).hexdigest()}

    def get(self, *, actor_tenant: str, tenant_id: str, key: str, version: int | None = None) -> bytes:
        self._authorize(actor_tenant, tenant_id)
        item = self._objects.get((tenant_id, key))
        if item is None or not item.versions:
            raise DocumentError("Objet introuvable.")
        index = (len(item.versions) if version is None else version) - 1
        if index < 0 or index >= len(item.versions):
            raise DocumentError("Version introuvable.")
        return item.versions[index]

    def presign(self, *, actor_tenant: str, tenant_id: str, key: str, expires_at: int) -> str:
        self._authorize(actor_tenant, tenant_id)
        if (tenant_id, key) not in self._objects:
            raise DocumentError("Objet introuvable.")
        payload = f"{tenant_id}:{key}:{expires_at}".encode()
        signature = hmac.new(self.signing_key, payload, hashlib.sha256).hexdigest()
        return f"local://{tenant_id}/{key}?expires={expires_at}&sig={signature}"

    def verify_presign(self, url: str, *, now: int) -> bool:
        parsed = urlsplit(url)
        fields = parse_qs(parsed.query)
        tenant_id = parsed.hostname or ""
        key = parsed.path.lstrip("/")
        try:
            expires_at = int(fields["expires"][0])
            signature = fields["sig"][0]
        except (KeyError, ValueError, IndexError) as exc:
            raise DocumentError("URL temporaire mal formée.") from exc
        if now > expires_at:
            return False
        payload = f"{tenant_id}:{key}:{expires_at}".encode()
        expected = hmac.new(self.signing_key, payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    @staticmethod
    def _authorize(actor_tenant: str, tenant_id: str) -> None:
        if not actor_tenant or actor_tenant != tenant_id:
            raise DocumentError("Isolation tenant : accès documentaire refusé.")
