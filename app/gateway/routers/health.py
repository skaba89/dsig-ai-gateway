from __future__ import annotations

import httpx
from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process answers. Says nothing about the model."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request):
    """Readiness: Ollama answers AND the configured model is installed."""
    settings = request.app.state.settings
    checks: dict[str, str] = {}
    try:
        installed = await request.app.state.ollama.installed_models()
        checks["ollama"] = "ok"
        checks["model"] = "ok" if settings.model in installed else "missing"
    except (httpx.HTTPError, ValueError, KeyError):
        checks["ollama"] = "unreachable"
        checks["model"] = "unknown"
    try:
        checks["keys"] = "ok" if request.app.state.keys.check() > 0 else "empty"
    except Exception:  # noqa: BLE001 - any failure means not ready
        checks["keys"] = "invalid"
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ready" if ready else "not_ready", "model": settings.model, "checks": checks},
        status_code=200 if ready else 503,
    )
