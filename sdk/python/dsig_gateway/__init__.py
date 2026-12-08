"""Client Python de la DSIG AI Gateway — A UTILISER COTE SERVEUR UNIQUEMENT.

La cle d'acces ne doit jamais etre embarquee dans un frontend (navigateur,
application mobile) : elle est lue dans l'environnement du backend.

    from dsig_gateway import GatewayClient
    gw = GatewayClient.from_env()            # DSIG_GATEWAY_URL, DSIG_GATEWAY_KEY
    print(gw.chat("Resume ce texte : ...").text)
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

__all__ = ["GatewayClient", "GatewayError", "ChatResult"]


class GatewayError(Exception):
    def __init__(self, status: int, code: str, request_id: str | None = None) -> None:
        super().__init__(f"{status} {code} (request_id={request_id})")
        self.status, self.code, self.request_id = status, code, request_id


@dataclass(frozen=True)
class ChatResult:
    text: str
    model: str
    request_id: str | None


class GatewayClient:
    def __init__(self, base_url: str, api_key: str, *, timeout_s: float = 240, max_retries: int = 3,
                 max_retry_wait_s: float = 60, transport: httpx.BaseTransport | None = None) -> None:
        if not api_key or len(api_key) < 32:
            raise ValueError("cle d'acces absente ou invalide")
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport,
                                  headers={"Authorization": f"Bearer {api_key}"})
        self.max_retries = max_retries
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

    def _request(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        for attempt in range(self.max_retries + 1):
            r = self._http.request(method, path, **kw)
            retryable = r.status_code in (429, 503) and attempt < self.max_retries
            if retryable:
                wait = float(r.headers.get("Retry-After", 2 ** attempt))
                time.sleep(min(wait, self.max_retry_wait_s))
                continue
            if r.status_code >= 400:
                try:
                    err = r.json().get("error", {})
                except ValueError:
                    err = {}
                raise GatewayError(r.status_code, err.get("code", "http_error"), err.get("request_id"))
            return r.json()
        raise AssertionError("unreachable")

    # --- endpoints -----------------------------------------------------------
    def chat(self, prompt: str, max_tokens: int = 128) -> ChatResult:
        d = self._request("POST", "/v1/chat", json={"prompt": prompt, "max_tokens": max_tokens})
        return ChatResult(d["text"], d["model"], d.get("request_id"))

    def submit_job(self, job_type: str, payload: dict[str, Any], *, priority: int = 5,
                   idempotency_key: str | None = None) -> dict[str, Any]:
        # Cle d'idempotence par defaut : un retry reseau ne cree jamais de doublon.
        key = idempotency_key or uuid.uuid4().hex
        return self._request("POST", "/v1/jobs", json={"type": job_type, "payload": payload,
                                                        "priority": priority, "idempotency_key": key})

    def job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/jobs/{job_id}")

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/v1/jobs/{job_id}")

    def wait_job(self, job_id: str, timeout_s: float = 600, poll_s: float = 2) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while True:
            j = self.job(job_id)
            if j["status"] in ("succeeded", "cancelled", "dead_lettered"):
                return j
            if time.monotonic() > deadline:
                raise TimeoutError(job_id)
            time.sleep(poll_s)
            poll_s = min(poll_s * 1.5, 15)

    def extract(self, filename: str, data: bytes) -> dict[str, Any]:
        return self._request("POST", "/v1/documents/extract", files={"file": (filename, data)})

    def rag_ingest(self, filename: str, data: bytes, collection: str = "default") -> dict[str, Any]:
        return self._request("POST", "/v1/rag/documents", files={"file": (filename, data)},
                             data={"collection": collection})

    def rag_query(self, question: str, collection: str = "default", top_k: int = 4) -> dict[str, Any]:
        return self._request("POST", "/v1/rag/query",
                             json={"question": question, "collection": collection, "top_k": top_k})
