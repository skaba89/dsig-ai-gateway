from __future__ import annotations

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
    settings = request.app.state.settings
    model = body.model or settings.model
    if model not in settings.allowed_models:
        raise HTTPException(400, "model_not_allowed")
    max_tokens = min(body.max_tokens, settings.max_tokens_cap)
    try:
        async with request.app.state.limiter.slot(principal.credential_id):
            out = await request.app.state.ollama.chat(
                model, [{"role": "user", "content": body.prompt}], max_tokens
            )
    except Rejected as exc:
        raise HTTPException(429, exc.reason, headers={"Retry-After": str(exc.retry_after)}) from None
    except ModelUnavailable:
        raise HTTPException(503, "model_unavailable") from None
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
