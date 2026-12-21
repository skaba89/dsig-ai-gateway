"""A01 — POST /v1/structured : génération contrainte par un schéma admis.

Scope `structured`, distinct de `chat`. Le modèle choisi doit déclarer la tâche
`structured` dans le registre des modèles (qualification préalable) ; sinon 503
`no_model_available`. Aucun outil n'est exécuté, aucun repli hors du registre.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request

from ..contracts import Principal, Usage
from ..contracts.structured import StructuredRequest, StructuredResponse
from ..deps import require_scope
from ..limiter import Rejected
from ..llm import ModelUnavailable
from ..structured import StructuredRefused, parse_output, system_prompt

router = APIRouter(prefix="/v1", tags=["structured"])

TASK = "structured"


@router.post("/structured", response_model=StructuredResponse)
async def structured(
    body: StructuredRequest,
    request: Request,
    principal: Principal = Depends(require_scope("structured")),
) -> StructuredResponse:
    state = request.app.state
    settings = state.settings
    if body.model is not None and body.model not in settings.allowed_models:
        raise HTTPException(400, "model_not_allowed")
    try:
        entry = state.structured_registry.admit(
            principal.tenant, body.schema_id, body.schema_version, body.json_schema, body.instructions)
    except StructuredRefused as exc:
        raise HTTPException(400, exc.code) from None
    max_tokens = min(body.max_tokens, entry.max_tokens, settings.structured_max_tokens_cap)
    messages = [{"role": "system", "content": system_prompt(body.instructions, body.json_schema)}]
    messages += [{"role": m.role, "content": m.content} for m in body.messages]
    chars = sum(len(m["content"]) for m in messages)
    m = state.metrics
    label = body.model or "default"
    estimate = chars // 3 + 1 + max_tokens
    async with state.quotas.guard(principal, "chat", estimate_tokens=estimate) as reservation:
        started = time.monotonic()
        try:
            async with state.limiter.slot(
                principal.credential_id, application=f"{principal.tenant}/{principal.app}"
            ):
                model, out = await state.router.complete(
                    TASK, messages, max_tokens, requested=body.model, json_schema=body.json_schema)
        except Rejected as exc:
            m.inference.labels(label, exc.reason).inc()
            raise HTTPException(429, exc.reason, headers={"Retry-After": str(exc.retry_after)}) from None
        except ModelUnavailable:
            m.inference.labels(label, "unavailable").inc()
            raise HTTPException(503, "model_unavailable") from None
        reservation.tokens = (out.prompt_tokens or 0) + (out.completion_tokens or 0)
        # Le modèle a travaillé : une sortie refusée ensuite reste décomptée.
        reservation.charge_on_failure = True
        reservation.meta["model"] = model
        reservation.meta["request_id"] = request.state.request_id
        m.tokens.labels(principal.tenant, "prompt").inc(out.prompt_tokens or 0)
        m.tokens.labels(principal.tenant, "completion").inc(out.completion_tokens or 0)
        m.inference_latency.labels(model).observe(time.monotonic() - started)
        if out.finish_reason == "length":
            m.inference.labels(model, "truncated").inc()
            raise HTTPException(422, "output_truncated")
        try:
            data = parse_output(out.text, body.json_schema)
        except StructuredRefused as exc:
            m.inference.labels(model, "invalid_output").inc()
            raise HTTPException(422, exc.code) from None
        m.inference.labels(model, "ok").inc()
    return StructuredResponse(
        model=model,
        schema_id=entry.id,
        schema_version=entry.version,
        data=data,
        request_id=request.state.request_id,
        usage=Usage(
            prompt_tokens=out.prompt_tokens,
            completion_tokens=out.completion_tokens,
            duration_ms=out.duration_ms,
        ),
    )
