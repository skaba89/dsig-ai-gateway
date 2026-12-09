from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request

from ..contracts import ChatRequest, ChatResponse, Principal, Usage
from ..deps import require_scope
from ..limiter import Rejected
from ..llm import ModelUnavailable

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
