"""Adaptateur local du contrat DSIG AI Gateway (C14).

Les applications de production doivent utiliser le SDK `dsig_gateway` du dépôt
dsig-ai-gateway. Cet adaptateur fixe le comportement partagé (délai, reprise,
coupe-circuit) et se teste sans réseau ni API payante.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Transport = Callable[[str, str, dict[str, Any] | None, float], tuple[int, dict[str, str], dict[str, Any]]]


class GatewayAdapterError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class GatewayAdapter:
    def __init__(self, transport: Transport, *, timeout_s: float = 30, failure_threshold: int = 3) -> None:
        if timeout_s <= 0 or failure_threshold < 1:
            raise ValueError("Délai et seuil du coupe-circuit doivent être positifs.")
        self.transport = transport
        self.timeout_s = timeout_s
        self.failure_threshold = failure_threshold
        self._failures = 0

    def chat(self, prompt: str, *, tenant_id: str, request_id: str) -> dict[str, Any]:
        if not prompt.strip() or not tenant_id or not request_id:
            raise GatewayAdapterError("invalid_request", "prompt, tenant_id et request_id sont obligatoires.")
        self._ensure_closed()
        try:
            payload = {"prompt": prompt, "tenant_id": tenant_id, "request_id": request_id}
            status, _headers, body = self.transport("POST", "/v1/chat", payload, self.timeout_s)
        except TimeoutError as exc:
            self._record_failure()
            raise GatewayAdapterError(
                "deadline", "Délai de lecture dépassé : le chat n'est pas rejoué.",
            ) from exc
        return self._interpret(status, body, retry_idempotent=False)

    def rag_query(self, question: str, *, tenant_id: str, request_id: str, collection: str) -> dict[str, Any]:
        if not collection:
            raise GatewayAdapterError("invalid_request", "collection est obligatoire.")
        return self._idempotent(
            "POST",
            "/v1/rag/query",
            {
                "question": question,
                "tenant_id": tenant_id,
                "request_id": request_id,
                "collection": collection,
            },
        )

    def _idempotent(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_closed()
        delay = 0.0
        for attempt in range(2):
            try:
                status, headers, body = self.transport(method, path, payload, self.timeout_s)
            except TimeoutError as exc:
                if attempt == 1:
                    self._record_failure()
                    raise GatewayAdapterError(
                        "deadline", "Délai dépassé après reprise de l'appel idempotent.",
                    ) from exc
                continue
            if status == 503 and attempt == 0:
                delay = _retry_after(headers)
                continue
            if delay and attempt == 1:
                payload = {**payload, "waited_s": delay}
            return self._interpret(status, body, retry_idempotent=True)
        self._record_failure()
        raise GatewayAdapterError("unavailable", "Service indisponible après reprise.")

    def _interpret(self, status: int, body: dict[str, Any], *, retry_idempotent: bool) -> dict[str, Any]:
        if status == 200 and isinstance(body.get("text"), str):
            self._failures = 0
            return body
        code = str((body.get("error") or {}).get("code", "upstream"))
        if status == 429 and code == "quota_exceeded":
            raise GatewayAdapterError("quota_exceeded", "Quota épuisé : aucune reprise.")
        if status >= 500:
            self._record_failure()
        if status >= 400:
            raise GatewayAdapterError(code, f"HTTP {status}")
        if not retry_idempotent:
            self._record_failure()
        raise GatewayAdapterError("invalid_response", "Réponse hors contrat.")

    def _ensure_closed(self) -> None:
        if self._failures >= self.failure_threshold:
            raise GatewayAdapterError("circuit_open", "Coupe-circuit ouvert.")

    def _record_failure(self) -> None:
        self._failures += 1


def _retry_after(headers: dict[str, str]) -> float:
    raw = headers.get("retry-after", "0")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.0
