from __future__ import annotations

import asyncio
import json
import time
from contextlib import aclosing

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import StreamingResponse

from ..contracts import ChatRequest, ChatResponse, Principal, Usage
from ..deps import require_scope
from ..limiter import Rejected
from ..llm import ModelUnavailable
from ..quota import QuotaExceeded
from ..quotas import QuotaUnavailable
from ..router import NoRoute

router = APIRouter(prefix="/v1", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    request: Request,
    principal: Principal = Depends(require_scope("chat")),
) -> ChatResponse:
    state = request.app.state
    settings = state.settings
    if body.model is not None and body.model not in settings.allowed_models:
        raise HTTPException(400, "model_not_allowed")
    max_tokens = min(body.max_tokens, settings.max_tokens_cap)
    m = state.metrics
    label = body.model or "default"
    # Estimation prudente pour la réservation (≈ 3 caractères par token + réponse
    # maximale) ; corrigée par les tokens réellement consommés à la confirmation.
    estimate = len(body.prompt) // 3 + 1 + max_tokens
    async with state.quotas.guard(principal, "chat", estimate_tokens=estimate) as reservation:
        started = time.monotonic()
        try:
            async with state.limiter.slot(
                principal.credential_id, application=f"{principal.tenant}/{principal.app}"
            ):
                # Le routeur choisit le modèle (tâche, mémoire, disjoncteur) ; un
                # modèle explicitement demandé n'est jamais substitué.
                model, out = await state.router.complete(
                    "chat", [{"role": "user", "content": body.prompt}], max_tokens,
                    requested=body.model)
        except Rejected as exc:
            m.inference.labels(label, exc.reason).inc()
            raise HTTPException(429, exc.reason, headers={"Retry-After": str(exc.retry_after)}) from None
        except ModelUnavailable:
            m.inference.labels(label, "unavailable").inc()
            raise HTTPException(503, "model_unavailable") from None
        m.inference.labels(model, "ok").inc()
        m.inference_latency.labels(model).observe(time.monotonic() - started)
        m.tokens.labels(principal.tenant, "prompt").inc(out.prompt_tokens or 0)
        m.tokens.labels(principal.tenant, "completion").inc(out.completion_tokens or 0)
        reservation.tokens = (out.prompt_tokens or 0) + (out.completion_tokens or 0)
        reservation.meta["model"] = model
        reservation.meta["request_id"] = request.state.request_id
    return ChatResponse(
        model=model,
        text=out.text,
        request_id=request.state.request_id,
        usage=Usage(
            prompt_tokens=out.prompt_tokens,
            completion_tokens=out.completion_tokens,
            duration_ms=out.duration_ms,
        ),
    )


def _sse(event: str, data: dict) -> str:
    # JSON encodes newlines, so user text cannot inject an SSE event.
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ClosingStream(StreamingResponse):
    """Close upstream and release resources even on a failed downstream send."""

    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()


@router.post("/chat/stream", response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {}}}})
async def chat_stream(
    body: ChatRequest,
    request: Request,
    principal: Principal = Depends(require_scope("chat")),
):
    state = request.app.state
    settings = state.settings
    if body.model is not None and body.model not in settings.allowed_models:
        raise HTTPException(400, "model_not_allowed")
    max_tokens = min(body.max_tokens, settings.max_tokens_cap)
    estimate = len(body.prompt) // 3 + 1 + max_tokens
    m = state.metrics
    request_id = request.state.request_id

    async def events():
        started = time.monotonic()
        model = body.model or "default"
        first = True
        terminal = None
        try:
            async with state.quotas.guard(principal, "chat", estimate_tokens=estimate) as reservation:
                queued = time.monotonic()
                async with state.limiter.slot(
                    principal.credential_id, application=f"{principal.tenant}/{principal.app}"
                ):
                    m.stream_queue.observe(time.monotonic() - queued)
                    async with asyncio.timeout(settings.request_timeout_s):
                        async with aclosing(state.router.stream(
                            "chat", [{"role": "user", "content": body.prompt}], max_tokens,
                            requested=body.model,
                        )) as chunks:
                            async for model, chunk in chunks:
                                if chunk.text:
                                    if first:
                                        m.stream_ttft.labels(model).observe(time.monotonic() - started)
                                        first = False
                                        # Prevent free partial output by repeated cancellation.
                                        reservation.charge_on_failure = True
                                        reservation.tokens = estimate
                                        reservation.meta.update(model=model, request_id=request_id)
                                    yield _sse("delta", {"text": chunk.text})
                                if chunk.completion is not None:
                                    out = chunk.completion
                                    reservation.tokens = (
                                        out.prompt_tokens + out.completion_tokens
                                        if out.prompt_tokens is not None and out.completion_tokens is not None
                                        else estimate
                                    )
                                    reservation.meta.update(model=model, request_id=request_id)
                                    m.tokens.labels(principal.tenant, "prompt").inc(out.prompt_tokens or 0)
                                    m.tokens.labels(principal.tenant, "completion").inc(
                                        out.completion_tokens or 0)
                                    if chunk.load_seconds is not None:
                                        m.stream_load.labels(model).observe(chunk.load_seconds)
                                    if chunk.tokens_per_second is not None:
                                        m.stream_speed.labels(model).observe(chunk.tokens_per_second)
                                    terminal = {
                                        "model": model, "request_id": request_id,
                                        "finish_reason": chunk.finish_reason,
                                        "usage": Usage(prompt_tokens=out.prompt_tokens,
                                                       completion_tokens=out.completion_tokens,
                                                       duration_ms=out.duration_ms).model_dump(),
                                    }
                            if terminal is None:
                                raise ModelUnavailable("incomplete_stream")
            # Only send done once quota settlement has succeeded.
            m.inference.labels(model, "ok").inc()
            m.inference_latency.labels(model).observe(time.monotonic() - started)
            yield _sse("done", terminal)
        except (asyncio.CancelledError, GeneratorExit):
            m.inference.labels(model, "cancelled").inc()
            raise
        except Rejected as exc:
            m.inference.labels(model, exc.reason).inc()
            yield _sse("error", {"code": exc.reason, "retry_after": exc.retry_after})
        except QuotaExceeded as exc:
            m.quota_rejections.labels(principal.tenant, exc.counter).inc()
            yield _sse("error", {"code": "quota_exceeded", "retry_after": exc.retry_after})
        except QuotaUnavailable:
            yield _sse("error", {"code": "quota_unavailable", "retry_after": 30})
        except TimeoutError:
            m.inference.labels(model, "timeout").inc()
            yield _sse("error", {"code": "timeout"})
        except (NoRoute, ModelUnavailable):
            m.inference.labels(model, "unavailable").inc()
            yield _sse("error", {"code": "model_unavailable"})

    return ClosingStream(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no",
    })
