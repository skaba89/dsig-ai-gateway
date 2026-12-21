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

import json
import math
import os
import time
import uuid
from collections.abc import Iterator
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
    DocumentAnalysis,
    IngestResult,
    JobType,
    JobView,
    ModelList,
    OcrResult,
    OrganizationView,
    QualityDecisionCreate,
    QualityDecisionView,
    QualityDossier,
    QualityDossierCreate,
    QualityDossierHistory,
    RagAnswer,
    SecurityView,
    StructuredRequest,
    StructuredResponse,
    UsageView,
)

__version__ = "0.5.0"
__all__ = [
    "GatewayClient", "GatewayError", "AuthenticationError", "PermissionDeniedError", "QuotaExceededError",
    "RateLimitedError", "UnavailableError", "InvalidRequestError", "DeadlineExceededError",
    "TERMINAL_JOB_STATUSES", "__version__",
]
TERMINAL_JOB_STATUSES = frozenset({"succeeded", "cancelled", "dead_lettered"})


class DeadlineExceededError(TimeoutError):
    """Budget global de l'appel ou de l'attente du travail épuisé."""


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
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _error(r: httpx.Response) -> GatewayError:
    try:
        payload = r.json()
    except ValueError:
        payload = None
    fields = payload.get("error") if isinstance(payload, dict) else None
    err = fields if isinstance(fields, dict) else {}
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


def _remaining(deadline: float, operation: str) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DeadlineExceededError(f"délai dépassé pour {operation}")
    return remaining


def _validate_timeout(seconds: float, *, allow_zero: bool = False) -> None:
    if not math.isfinite(seconds) or seconds < 0 or (seconds == 0 and not allow_zero):
        raise ValueError("délai invalide")


class GatewayClient:
    def __init__(self, base_url: str, api_key: str, *, timeout_s: float = 240, connect_timeout_s: float = 5,
                 max_retries: int = 3, max_retry_wait_s: float = 60,
                 transport: httpx.BaseTransport | None = None,
                 http_client: httpx.Client | None = None) -> None:
        if not api_key or len(api_key) < 32:
            raise ValueError("clé d'accès absente ou invalide")
        _validate_timeout(timeout_s)
        _validate_timeout(connect_timeout_s)
        _validate_timeout(max_retry_wait_s, allow_zero=True)
        self._headers = {
            "Authorization": f"Bearer {api_key}", "User-Agent": f"dsig-gateway-python/{__version__}",
        }
        if http_client is not None:  # client fourni (tests de contrat, proxy d'entreprise)
            self._http = http_client
        else:
            self._http = httpx.Client(base_url=base_url.rstrip("/"), transport=transport,
                                      timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s))
        self.max_retries = max(0, max_retries)
        self.max_retry_wait_s = max_retry_wait_s
        self._timeout_s = timeout_s

    @classmethod
    def from_env(cls, **kw: Any) -> GatewayClient:
        return cls(os.environ["DSIG_GATEWAY_URL"], os.environ["DSIG_GATEWAY_KEY"], **kw)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GatewayClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _retry_wait(self, attempt: int, hint: float | None, deadline: float, operation: str) -> None:
        delay = min(hint if hint is not None else 2 ** attempt, self.max_retry_wait_s)
        time.sleep(min(delay, _remaining(deadline, operation)))

    def _attempt_timeout(self, remaining: float) -> httpx.Timeout:
        limits = {
            phase: min(value, remaining) if value is not None else remaining
            for phase, value in self._http.timeout.as_dict().items()
        }
        return httpx.Timeout(**limits)

    def _request(self, method: str, path: str, *, idempotent: bool, request_id: str | None = None,
                 deadline: float | None = None, **kw: Any) -> Any:
        request_deadline = time.monotonic() + self._timeout_s
        deadline = request_deadline if deadline is None else min(deadline, request_deadline)
        operation = f"{method} {path}"
        # Le client HTTP fourni peut être partagé entre plusieurs tenants.
        headers = self._headers.copy()
        if request_id:
            headers["X-Request-ID"] = request_id
        for attempt in range(self.max_retries + 1):
            remaining = _remaining(deadline, operation)
            last = attempt == self.max_retries
            try:
                r = self._http.request(method, path, headers=headers, auth=None, follow_redirects=False,
                                       timeout=self._attempt_timeout(remaining), **kw)
            except httpx.ConnectError:
                _remaining(deadline, operation)
                if last:
                    raise
                self._retry_wait(attempt, None, deadline, operation)
                continue
            except httpx.TimeoutException:
                _remaining(deadline, operation)
                if last or not idempotent:
                    raise
                self._retry_wait(attempt, None, deadline, operation)
                continue
            # Une réponse reçue n'est jamais remplacée par DeadlineExceededError :
            # la passerelle a traité (et facturé) la requête ; masquer ce résultat
            # pousserait l'application à rappeler une opération non idempotente.
            if r.is_success:
                return r.json()
            err = _error(r)
            if isinstance(err, (RateLimitedError, UnavailableError)) and not last:
                self._retry_wait(attempt, err.retry_after, deadline, operation)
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

    def structured(self, request: StructuredRequest, *,
                   request_id: str | None = None) -> StructuredResponse:
        """Sortie JSON conforme au schéma admis, ou erreur (jamais réparée).

        Not retried on 503: the engine may already have run. 400 schema_* means the
        schema or instructions are not registered for this tenant.
        """
        return cast(StructuredResponse, self._request("POST", "/v1/structured", idempotent=False,
                                                      request_id=request_id, json=dict(request)))

    def chat_stream(self, prompt: str, *, max_tokens: int = 128, model: str | None = None,
                    request_id: str | None = None) -> Iterator[dict[str, Any]]:
        """Close the iterator to abort. A broken stream may already be billed.

        An incomplete_stream or invalid_stream error carries the available
        request ID for reconciliation. Never replay the POST automatically.
        A new call starts a separate generation, even with the same ID.
        """
        body: dict[str, Any] = {"prompt": prompt, "max_tokens": max_tokens}
        if model:
            body["model"] = model
        headers = {**self._headers, "Accept": "text/event-stream"}
        if request_id:
            headers["X-Request-ID"] = request_id
        deadline = time.monotonic() + self._timeout_s
        try:
            with self._http.stream("POST", "/v1/chat/stream", headers=headers, json=body,
                                   auth=None, follow_redirects=False,
                                   timeout=self._attempt_timeout(self._timeout_s)) as response:
                request_id = response.headers.get("X-Request-ID") or request_id
                if not response.is_success:
                    response.read()
                    raise _error(response)
                if not response.headers.get("content-type", "").startswith("text/event-stream"):
                    raise UnavailableError(503, "invalid_stream", request_id=request_id)
                event, lines = "", []
                for line in response.iter_lines():
                    _remaining(deadline, "POST /v1/chat/stream")
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        lines.append(line[5:].lstrip())
                    elif not line and not lines:
                        event = ""
                    elif not line:
                        data = json.loads("\n".join(lines))
                        if not isinstance(data, dict) or event not in {"delta", "done", "error"}:
                            raise UnavailableError(503, "invalid_stream", request_id=request_id)
                        yield {"event": event, "data": data}
                        if event in {"done", "error"}:
                            return
                        event, lines = "", []
                raise UnavailableError(503, "incomplete_stream", request_id=request_id)
        except httpx.TransportError:
            raise UnavailableError(503, "incomplete_stream", request_id=request_id) from None
        except json.JSONDecodeError:
            raise UnavailableError(503, "invalid_stream", request_id=request_id) from None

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

    def quality_submit(self, body: QualityDossierCreate, *, request_id: str | None = None) -> QualityDossier:
        return cast(QualityDossier, self._request(
            "POST", "/v1/quality/dossiers", idempotent=True, request_id=request_id, json=body,
        ))

    def quality_dossier(self, dossier_id: str) -> QualityDossier:
        path = f"/v1/quality/dossiers/{quote(dossier_id, safe='')}"
        return cast(QualityDossier, self._request("GET", path, idempotent=True))

    def quality_decide(
        self, dossier_id: str, body: QualityDecisionCreate, *, request_id: str | None = None,
    ) -> QualityDecisionView:
        path = f"/v1/quality/dossiers/{quote(dossier_id, safe='')}/decision"
        return cast(QualityDecisionView, self._request(
            "POST", path, idempotent=True, request_id=request_id, json=body,
        ))

    def quality_history(self, dossier_id: str) -> QualityDossierHistory:
        path = f"/v1/quality/dossiers/{quote(dossier_id, safe='')}/history"
        return cast(QualityDossierHistory, self._request("GET", path, idempotent=True))

    # --- travaux asynchrones ---------------------------------------------------
    def submit_job(self, job_type: JobType, payload: dict[str, Any], *, priority: int = 5,
                   idempotency_key: str | None = None, request_id: str | None = None) -> JobView:
        # Clé d'idempotence par défaut : une nouvelle tentative ne crée jamais de doublon.
        key = idempotency_key or uuid.uuid4().hex
        return cast(JobView, self._request(
            "POST", "/v1/jobs", idempotent=True, request_id=request_id,
            json={"type": job_type, "payload": payload, "priority": priority, "idempotency_key": key}))

    def job(self, job_id: str) -> JobView:
        return self._get_job(job_id)

    def _get_job(self, job_id: str, deadline: float | None = None) -> JobView:
        path = f"/v1/jobs/{quote(job_id, safe='')}"
        return cast(JobView, self._request("GET", path, idempotent=True, deadline=deadline))

    def cancel_job(self, job_id: str) -> JobView:
        path = f"/v1/jobs/{quote(job_id, safe='')}"
        return cast(JobView, self._request("DELETE", path, idempotent=True))

    def wait_job(self, job_id: str, timeout_s: float = 600, poll_s: float = 2) -> JobView:
        _validate_timeout(timeout_s)
        _validate_timeout(poll_s, allow_zero=True)
        deadline = time.monotonic() + timeout_s
        while True:
            j = self._get_job(job_id, deadline)
            if j["status"] in TERMINAL_JOB_STATUSES:
                return j
            time.sleep(min(poll_s, _remaining(deadline, f"le travail {job_id}")))
            poll_s = min(poll_s * 1.5, 15)

    # --- documents et RAG ------------------------------------------------------
    def extract(self, filename: str, data: bytes) -> OcrResult:
        return cast(OcrResult, self._request("POST", "/v1/documents/extract", idempotent=False,
                                             files={"file": (filename, data)}))

    def analyze(self, filename: str, data: bytes) -> DocumentAnalysis:
        """V23 : type et champs PROPOSÉS (règles déterministes) ; à valider par un humain."""
        return cast(DocumentAnalysis, self._request("POST", "/v1/documents/analyze", idempotent=False,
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
