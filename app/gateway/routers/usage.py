"""GET /v1/usage : consommation du tenant et de l'application appelants (V12).

Un appelant ne voit jamais la consommation d'un autre tenant : l'identité
vient de la clé, aucun paramètre ne permet d'en désigner un autre.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from ..contracts import Principal
from ..contracts.admin import UsageView
from ..deps import require_scope

router = APIRouter(prefix="/v1", tags=["usage"])


@router.get("/usage", response_model=UsageView)
async def usage(request: Request, principal: Principal = Depends(require_scope("usage:read"))) -> UsageView:
    try:
        view = await run_in_threadpool(request.app.state.quotas.usage, principal)
    except RedisError:
        raise HTTPException(503, "quota_unavailable") from None
    if view is None:
        raise HTTPException(404, "quotas_disabled")
    return view
