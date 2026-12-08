"""GET /v1/models : inventaire du registre (V11), sans aucune donnée client."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..contracts import Principal
from ..contracts.admin import ModelList
from ..deps import require_scope

router = APIRouter(prefix="/v1", tags=["models"])


@router.get("/models", response_model=ModelList)
async def list_models(request: Request,
                      _: Principal = Depends(require_scope("models:read"))) -> ModelList:
    return await request.app.state.router.inventory()
