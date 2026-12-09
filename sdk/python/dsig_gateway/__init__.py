"""Client Python de la DSIG AI Gateway — À UTILISER CÔTÉ SERVEUR UNIQUEMENT.

La clé d'accès ne doit jamais être embarquée dans un frontend (navigateur,
application mobile) : elle est lue dans l'environnement du backend.

    from dsig_gateway import GatewayClient
    with GatewayClient.from_env() as gw:          # DSIG_GATEWAY_URL, DSIG_GATEWAY_KEY
        print(gw.chat("Résume ce texte : ...")["text"])

Politique de nouvelle tentative (bornée, jamais de doublon facturé) :
- 429 et 503 : la passerelle n'a rien traité ; on attend Retry-After (borné).
- Erreur de connexion : la requête n'est pas partie ; on réessaie.
- Délai de lecture dépassé : on ne réessaie QUE les appels idempotents
  (GET, DELETE, travaux avec clé d'idempotence) ; un chat pourrait avoir été
  traité et décompté, l'erreur est donc remontée telle quelle.
- 429 ``quota_exceeded`` : quota du plan épuisé, jamais réessayé.
"""
from __future__ import annotations

import os
import time
import uuid
from email.utils import parsedate_to_datetime
from typing import Any, cast
from urllib.parse import quote

import httpx

from .types import (
    AdminDocumentList,
    AdminJobList,
    AuditList,
    ChatResponse,
    ConfigView,
    DeleteResult,
    IngestResult,
    JobType,
    JobView,
    ModelList,
    OcrResult,
    OrganizationView,
    RagAnswer,
    SecurityView,
    UsageView,
)

__version__ = "0.5.0"
__all__ = [
    "GatewayClient", "GatewayError", "AuthenticationError", "PermissionDeniedError", "QuotaExceededError",
    "RateLimitedError", "UnavailableError", "InvalidRequestError", "TERMINAL_JOB_STATUSES", "__version__",
]
TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled", "dead_lettered"})


class GatewayError(Exception):
    """Erreur renvoyée par la passerelle (enveloppe ``{"error": {...}}``)."""

    def __init__(self, status: int, code: str, message: str = "", request_id: str | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(f"{status} {code}: {message} (request_id={request_id})")
        self.status, self.code, self.message = status, code, message
        self.request_id, self.retry_after = request_id, retry_after


class AuthenticationError(GatewayError):
    """401 : clé absente, invalide, désactivée ou expirée."""


class PermissionDeniedError(GatewayError):
    """403 : la clé n'a pas le scope requis."""


class QuotaExceededError(GatewayError):
    """429 quota_exceeded : quota du plan épuisé (``retry_after`` = début de la période suivante)."""


class RateLimitedError(GatewayError):
    """429 de débit : la passerelle est occupée (une inférence à la fois)."""


class UnavailableError(GatewayError):
    """503 : modèle, file ou compteur de quotas indisponible."""


class InvalidRequestError(GatewayError):
    """400, 404, 409, 413, 415, 422 : requête à corriger, jamais réessayée."""


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _error(r: httpx.Response) -> GatewayError:
    try:
        err = r.json().get("error") or {}
    except ValueError:
        err = {}
    code = err.get("code", "http_error")
    request_id = err.get("request_id") or r.headers.get("X-Request-ID")
    retry_after = _retry_after(r.headers.get("Retry-After"))
    args = (r.status_code, code, err.get("message", ""), request_id, retry_after)
    if r.status_code == 401:
        return AuthenticationError(*args)
    if r.status_code == 403:
        return PermissionDeniedError(*args)
    if r.status_code == 429:
        return (QuotaExceededError if code == "quota_exceeded" else RateLimitedError)(*args)
    if r.status_code == 503:
        return UnavailableError(*args)
    if 400 <= r.status_code < 500:
        return InvalidRequestError(*args)
    return GatewayError(*args)


class GatewayClient:
    def __init__(self, base_url: str, api_key: str, *, timeout_s: float = 240, connect_timeout_s: float = 5,
                 max_retries: int = 3, max_retry_wait_s: float = 60,
                 transport: httpx.BaseTransport | None = None,
                 http_client: httpx.Client | None = None) -> None:
        if not api_key or len(api_key) < 32:
            raise ValueError("clé d'accès absente ou invalide")
        headers = {"Authorization": f"Bearer {api_key}", "User-Agent": f"dsig-gateway-python/{__version__}"}
        if http_client is not None:  # client fourni (tests de contrat, proxy d'entreprise)
            http_client.headers.update(headers)
            self._http = http_client
        else:
            self._http = httpx.Client(base_url=base_url.rstrip("/"), transport=transport, headers=headers,
                                      timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s))
        self.max_retries = max(0, max_retries)
        self.max_retry_wait_s = max_retry_wait_s

    @classmethod
    def from_env(cls, **kw: Any) -> GatewayClient:
        return cls(os.environ["DSIG_GATEWAY_URL"], os.environ["DSIG_GATEWAY_KEY"], **kw)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GatewayClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _sleep(self, attempt: int, hint: float | None) -> None:
        time.sleep(min(hint if hint is not None else 2 ** attempt, self.max_retry_wait_s))

    def _request(self, method: str, path: str, *, idempotent: bool, request_id: str | None = None,
                 **kw: Any) -> Any:
        headers = {"X-Request-ID": request_id} if request_id else None
        for attempt in range(self.max_retries + 1):
            last = attempt == self.max_retries
            try:
                r = self._http.request(method, path, headers=headers, **kw)
            except httpx.ConnectError:
                if last:
                    raise
                self._sleep(attempt, None)
                continue
            except httpx.TimeoutException:
                if last or not idempotent:
                    raise
                self._sleep(attempt, None)
                continue
            if r.status_code < 400:
                return r.json()
            err = _error(r)
            if isinstance(err, (RateLimitedError, UnavailableError)) and not last:
                self._sleep(attempt, err.retry_after)
                continue
            raise err
        raise AssertionError("unreachable")

    # --- inférence -------------------------------------------------------------
    def chat(self, prompt: str, *, max_tokens: int = 128, model: str | None = None,
             request_id: str | None = None) -> ChatResponse:
        body: dict[str, Any] = {"prompt": prompt, "max_tokens": max_tokens}
        if model:
            body["model"] = model
        return cast(ChatResponse, self._request("POST", "/v1/chat", idempotent=False, request_id=request_id,
                                                json=body))

    def models(self) -> ModelList:
        return cast(ModelList, self._request("GET", "/v1/models", idempotent=True))

    def usage(self) -> UsageView:
        return cast(UsageView, self._request("GET", "/v1/usage", idempotent=True))

    # --- administration en lecture (V21, scope admin:read, tenant appelant uniquement) ---
    def admin_organization(self) -> OrganizationView:
        return cast(OrganizationView, self._request("GET", "/v1/admin/organization", idempotent=True))

    def admin_security(self) -> SecurityView:
        return cast(SecurityView, self._request("GET", "/v1/admin/security", idempotent=True))

    def admin_config(self) -> ConfigView:
        return cast(ConfigView, self._request("GET", "/v1/admin/config", idempotent=True))

    def admin_jobs(self) -> AdminJobList:
        return cast(AdminJobList, self._request("GET", "/v1/admin/jobs", idempotent=True))

    def admin_documents(self, limit: int = 50) -> AdminDocumentList:
        return cast(AdminDocumentList, self._request("GET", "/v1/admin/documents", idempotent=True,
                                                     params={"limit": limit}))

    def admin_audit(self, limit: int = 100) -> AuditList:
        return cast(AuditList, self._request("GET", "/v1/admin/audit", idempotent=True,
                                             params={"limit": limit}))

    # --- travaux asynchrones ---------------------------------------------------
    def submit_job(self, job_type: JobType, payload: dict[str, Any], *, priority: int = 5,
                   idempotency_key: str | None = None, request_id: str | None = None) -> JobView:
        # Clé d'idempotence par défaut : une nouvelle tentative ne crée jamais de doublon.
        key = idempotency_key or uuid.uuid4().hex
        return cast(JobView, self._request(
            "POST", "/v1/jobs", idempotent=True, request_id=request_id,
            json={"type": job_type, "payload": payload, "priority": priority, "idempotency_key": key}))

    def job(self, job_id: str) -> JobView:
        return cast(JobView, self._request("GET", f"/v1/jobs/{job_id}", idempotent=True))

    def cancel_job(self, job_id: str) -> JobView:
        return cast(JobView, self._request("DELETE", f"/v1/jobs/{job_id}", idempotent=True))

    def wait_job(self, job_id: str, timeout_s: float = 600, poll_s: float = 2) -> JobView:
        deadline = time.monotonic() + timeout_s
        while True:
            j = self.job(job_id)
            if j["status"] in TERMINAL_JOB_STATUSES:
                return j
            if time.monotonic() > deadline:
                raise TimeoutError(job_id)
            time.sleep(poll_s)
            poll_s = min(poll_s * 1.5, 15)

    # --- documents et RAG ------------------------------------------------------
    def extract(self, filename: str, data: bytes) -> OcrResult:
        return cast(OcrResult, self._request("POST", "/v1/documents/extract", idempotent=False,
                                             files={"file": (filename, data)}))

    def rag_ingest(self, filename: str, data: bytes, collection: str = "default") -> IngestResult:
        # Idempotent côté passerelle (déduplication par empreinte du contenu).
        return cast(IngestResult, self._request("POST", "/v1/rag/documents", idempotent=True,
                                                files={"file": (filename, data)},
                                                data={"collection": collection}))

    def rag_query(self, question: str, collection: str = "default", top_k: int = 4,
                  request_id: str | None = None, mode: str = "vector") -> RagAnswer:
        """``grounded`` faux dans la réponse : ne pas présenter le texte comme vérifié."""
        body = {"question": question, "collection": collection, "top_k": top_k, "mode": mode}
        return cast(RagAnswer, self._request("POST", "/v1/rag/query", idempotent=False, request_id=request_id,
                                             json=body))

    def rag_delete(self, document_id: str) -> DeleteResult:
        """Suppression effective du document, de ses fragments et vecteurs (V24)."""
        path = f"/v1/rag/documents/{quote(document_id, safe='')}"
        return cast(DeleteResult, self._request("DELETE", path, idempotent=True))
