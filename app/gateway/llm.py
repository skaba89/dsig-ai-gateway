"""Local Ollama client. There is deliberately no other provider: no paid
API, no commercial fallback, no external secret (Phase 4)."""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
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
    # "stop" ou "length" quand Ollama le précise ; None sinon.
    finish_reason: str | None = None


@dataclass(frozen=True)
class StreamChunk:
    text: str = ""
    completion: Completion | None = None
    finish_reason: str | None = None
    load_seconds: float | None = None
    tokens_per_second: float | None = None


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

    @property
    def context_tokens(self) -> int:
        return self._num_ctx

    async def aclose(self) -> None:
        await self._client.aclose()

    async def installed_models(self) -> set[str]:
        res = await self._client.get("/api/tags", timeout=5)
        res.raise_for_status()
        return {m["name"] for m in res.json().get("models", [])}

    async def installed_model_digests(self) -> dict[str, str]:
        """Fresh local manifest identity for strict opt-in business routing.

        No optimistic tag-only match, malformed/duplicate entry or cached result.
        """
        res = await self._client.get("/api/tags", timeout=5)
        res.raise_for_status()
        digests: dict[str, str] = {}
        for item in res.json()["models"]:
            name, digest = item["name"], item["digest"]
            if not isinstance(name, str) or not isinstance(digest, str) or name in digests:
                raise ValueError("invalid model inventory")
            digest = digest.removeprefix("sha256:").removeprefix("sha256-")
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("invalid model digest")
            digests[name] = digest
        return digests

    async def loaded_models(self) -> set[str]:
        res = await self._client.get("/api/ps", timeout=2)
        res.raise_for_status()
        return {model["name"] for model in res.json()["models"] if isinstance(model["name"], str)}

    async def chat(self, model: str, messages: list[dict[str, str]], max_tokens: int,
                   json_schema: dict | None = None) -> Completion:
        options: dict = {"num_ctx": self._num_ctx, "num_predict": max_tokens}
        if self._num_thread:
            options["num_thread"] = self._num_thread
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": options,
        }
        if json_schema is not None:
            # Génération contrainte par le schéma (Ollama « format ») et déterministe ;
            # la sortie reste revalidée par la passerelle.
            payload["format"] = json_schema
            options["temperature"] = 0
        started = time.monotonic()
        try:
            res = await self._client.post("/api/chat", json=payload)
            res.raise_for_status()
            data = res.json()
            if not isinstance(data, dict) or "error" in data or data.get("done", True) is not True:
                raise ModelUnavailable("invalid_completion")
            text = data["message"]["content"]
            if not isinstance(text, str):
                raise ModelUnavailable("invalid_completion")
            counts = (data.get("prompt_eval_count"), data.get("eval_count"))
            if any(v is not None and (type(v) is not int or v < 0) for v in counts):
                raise ModelUnavailable("invalid_usage")
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise ModelUnavailable("chat_unavailable") from exc
        reason = data.get("done_reason")
        return Completion(
            text=text,
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=data.get("eval_count"),
            duration_ms=int((time.monotonic() - started) * 1000),
            finish_reason=reason if reason in ("stop", "length") else None,
        )

    async def stream_chat(self, model: str, messages: list[dict[str, str]],
                          max_tokens: int) -> AsyncIterator[StreamChunk]:
        """Forward genuine Ollama NDJSON content, not thinking or buffered text."""
        options = {"num_ctx": self._num_ctx, "num_predict": max_tokens}
        if self._num_thread:
            options["num_thread"] = self._num_thread
        started = time.monotonic()
        try:
            async with self._client.stream("POST", "/api/chat", json={
                "model": model, "messages": messages, "stream": True,
                "think": False, "options": options,
            }) as res:
                res.raise_for_status()
                async for line in res.aiter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if not isinstance(data, dict) or "error" in data:
                        raise ModelUnavailable("invalid_stream")
                    message = data.get("message", {})
                    if not isinstance(message, dict) or type(data.get("done", False)) is not bool:
                        raise ModelUnavailable("invalid_stream")
                    text = message.get("content", "")
                    if not isinstance(text, str):
                        raise ModelUnavailable("invalid_stream")
                    if data.get("done") is not True:
                        if text:
                            yield StreamChunk(text=text)
                        continue
                    if data.get("done") is True:
                        prompt, tokens = data.get("prompt_eval_count"), data.get("eval_count")
                        if any(v is not None and (type(v) is not int or v < 0) for v in (prompt, tokens)):
                            raise ModelUnavailable("invalid_usage")
                        if text:
                            yield StreamChunk(text=text)
                        duration = data.get("eval_duration")
                        load = data.get("load_duration")
                        reason = data.get("done_reason")
                        yield StreamChunk(
                            completion=Completion(
                                "", prompt, tokens, int((time.monotonic() - started) * 1000)),
                            finish_reason=reason if reason in ("stop", "length") else None,
                            load_seconds=load / 1e9 if type(load) is int and load >= 0 else None,
                            tokens_per_second=(tokens * 1e9 / duration
                                               if tokens is not None and type(duration) is int
                                               and duration > 0 else None),
                        )
                        return
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
            raise ModelUnavailable("stream_unavailable") from exc
        raise ModelUnavailable("incomplete_stream")
