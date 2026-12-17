"""Local Ollama client. There is deliberately no other provider: no paid
API, no commercial fallback, no external secret (Phase 4)."""
from __future__ import annotations

import time
from dataclasses import dataclass

import httpx


class ModelUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    duration_ms: int


class OllamaClient:
    def __init__(
        self,
        base_url: str,
        timeout_s: float,
        num_ctx: int,
        transport: httpx.AsyncBaseTransport | None = None,
        num_thread: int | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url, timeout=timeout_s, trust_env=False, transport=transport
        )
        self._num_ctx = num_ctx
        self._num_thread = num_thread

    async def aclose(self) -> None:
        await self._client.aclose()

    async def installed_models(self) -> set[str]:
        res = await self._client.get("/api/tags", timeout=5)
        res.raise_for_status()
        return {m["name"] for m in res.json().get("models", [])}

    async def loaded_models(self) -> set[str]:
        res = await self._client.get("/api/ps", timeout=2)
        res.raise_for_status()
        return {model["name"] for model in res.json()["models"] if isinstance(model["name"], str)}

    async def chat(self, model: str, messages: list[dict[str, str]], max_tokens: int) -> Completion:
        options = {"num_ctx": self._num_ctx, "num_predict": max_tokens}
        if self._num_thread:
            options["num_thread"] = self._num_thread
        started = time.monotonic()
        try:
            res = await self._client.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "think": False,
                    "options": options,
                },
            )
            res.raise_for_status()
            data = res.json()
            text = data["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise ModelUnavailable(str(exc)) from exc
        return Completion(
            text=text,
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=data.get("eval_count"),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
