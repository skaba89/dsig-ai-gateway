"""Application factory. Lots plug their routers in via ``include_routers``;
they do not edit the middleware or error handling defined here."""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from .auth import KeyStore
from .config import Settings
from .limiter import InferenceLimiter
from .llm import OllamaClient
from .metrics import Metrics
from .quota import QuotaExceeded, Unlimited
from .quotas import QuotaUnavailable
from .router import DEFAULT_REGISTRY, ModelRouter, NoRoute, host_headroom_mib, load_registry
from .routers import admin, chat, documents, health, jobs, metrics, models, quality, rag, structured, usage
from .structured import load_registry as load_structured_registry

log = logging.getLogger("dsig.gateway")


def body_limit(path: str, overrides: dict[str, int], default: int) -> int:
    """Limite de corps applicable : un préfixe ne couvre que lui-même et ses sous-chemins
    (`/v1/documents` couvre `/v1/documents/extract`, jamais `/v1/documentsX`)."""
    return next((v for p, v in overrides.items() if path == p or path.startswith(p + "/")), default)

# Identifiant de corrélation accepté d'un appelant (SaaS DSIG) : borné et sans
# caractère spécial, pour ne jamais injecter quoi que ce soit dans les journaux.
_CORRELATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")


def error(status: int, code: str, message: str, request_id: str | None, headers=None):
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request_id}},
        status_code=status,
        headers=headers,
    )


def create_app(
    settings: Settings | None = None,
    ollama_transport: httpx.AsyncBaseTransport | None = None,
    redis_client=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    # Routes d'envoi (V05) : limite plus large, propre à cette application (aucun état global).
    body_limits: dict[str, int] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.ollama = OllamaClient(
            settings.ollama_url, settings.request_timeout_s, settings.num_ctx, ollama_transport,
            num_thread=settings.num_thread,
        )
        app.state.router = ModelRouter(
            app.state.ollama,
            load_registry(settings.models_file or DEFAULT_REGISTRY, settings.allowed_models,
                          settings.model),
            settings.model, metrics=app.state.metrics, reserve_mib=settings.host_reserve_mib,
            headroom=app.state.headroom, engine_memory=settings.engine_memory_probe)
        try:
            yield
        finally:
            await app.state.ollama.aclose()

    openapi = "/v1/openapi.json" if settings.expose_openapi else None
    app = FastAPI(
        title="DSIG AI Gateway",
        version="0.5.0-dev",
        docs_url=None,
        redoc_url=None,
        openapi_url=openapi,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.keys = KeyStore(settings.keys_file)
    # Registre illisible ou invalide : échec au démarrage, jamais d'admission partielle.
    app.state.structured_registry = load_structured_registry(settings.structured_registry_file)
    app.state.limiter = InferenceLimiter(
        settings.min_interval_s, settings.max_waiters, settings.max_wait_s, settings.inference_app_priorities
    )
    app.state.metrics = Metrics()
    # Sonde mémoire de l'hôte (remplaçable en test).
    app.state.headroom = host_headroom_mib
    # V12 remplace ce backend quand des plans sont configurés.
    app.state.quotas = Unlimited()
    # V04 : file de travaux active seulement si Valkey est configure.
    app.state.queue = None
    if redis_client is None and settings.redis_url:
        from redis import Redis

        redis_client = Redis.from_url(settings.redis_url, socket_timeout=5, socket_connect_timeout=3)
    if redis_client is not None:
        from .queue import JobQueue

        app.state.queue = JobQueue(redis_client)
    if settings.quotas_enabled:
        if redis_client is None:
            raise ValueError("QUOTAS_ENABLED exige REDIS_URL (Valkey)")
        from .quotas import PlanBook, ValkeyQuotas

        app.state.quotas = ValkeyQuotas(redis_client, PlanBook.load(settings.plans_file))
    # V03/V06 : base et embeddings actifs seulement si configures.
    app.state.db = None
    app.state.embedder = None
    if settings.database_url:
        from .db import make_engine

        app.state.db = make_engine(settings.database_url)
    if settings.embed_model:
        from .rag.embed import OllamaEmbedder

        app.state.embedder = OllamaEmbedder(settings.ollama_url, settings.embed_model,
                                            settings.embed_dimensions, settings.embed_ollama_name,
                                            keep_alive="0" if settings.sequential_models else None)

    @app.middleware("http")
    async def envelope(request: Request, call_next):
        inbound = request.headers.get("x-request-id", "")
        rid = inbound if _CORRELATION.match(inbound) else uuid.uuid4().hex
        request.state.request_id = rid
        started = time.monotonic()
        if request.method in {"POST", "PUT", "PATCH"}:
            limit = body_limit(request.url.path, body_limits, settings.body_limit_bytes)
            try:
                size = int(request.headers.get("content-length", "-1"))
            except ValueError:
                size = -1
            if size < 0 or size > limit:
                return error(413, "body_size", "Missing or too large Content-Length", rid)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        # Reponses API : jamais mises en cache, jamais reinterpretees par un navigateur.
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        elapsed = time.monotonic() - started
        # Gabarit de route, jamais l'URL brute (pas d'identifiant dans les étiquettes).
        route = getattr(request.scope.get("route"), "path", "unmatched")
        app.state.metrics.http_requests.labels(route, request.method, str(response.status_code)).inc()
        app.state.metrics.http_latency.labels(route).observe(elapsed)
        # Audit line: metadata only, never the prompt or document content.
        log.info(
            json.dumps(
                {
                    "request_id": rid,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "tenant": getattr(request.state, "tenant", None),
                    "ms": int(elapsed * 1000),
                }
            )
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = exc.detail if isinstance(exc.detail, str) else "error"
        return error(
            exc.status_code,
            code,
            code.replace("_", " "),
            getattr(request.state, "request_id", None),
            exc.headers,
        )

    @app.exception_handler(QuotaExceeded)
    async def quota_error(request: Request, exc: QuotaExceeded):
        tenant = getattr(request.state, "tenant", None) or "unknown"
        app.state.metrics.quota_rejections.labels(tenant, exc.counter).inc()
        return error(429, "quota_exceeded", f"Quota exceeded: {exc.counter}",
                     getattr(request.state, "request_id", None),
                     {"Retry-After": str(exc.retry_after)})

    @app.exception_handler(QuotaUnavailable)
    async def quota_unavailable(request: Request, exc: QuotaUnavailable):
        # Fermeture par défaut : sans compteur fiable, pas de consommation.
        return error(503, "quota_unavailable", "Quota service unavailable",
                     getattr(request.state, "request_id", None), {"Retry-After": "30"})

    @app.exception_handler(NoRoute)
    async def no_route(request: Request, exc: NoRoute):
        # Raisons par modèle (désactivé, disjoncté, mémoire...) : aucune donnée client.
        detail = ", ".join(f"{m}={r}" for m, r in exc.reasons.items())
        return error(503, "no_model_available", f"No model for {exc.task}: {detail}",
                     getattr(request.state, "request_id", None), {"Retry-After": "30"})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Do not echo the submitted input back (it may contain client data).
        fields = [".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()]
        return error(
            422,
            "validation_error",
            "Invalid fields: " + ", ".join(fields),
            getattr(request.state, "request_id", None),
        )

    app.include_router(health.router)
    app.include_router(metrics.router)
    app.include_router(chat.router)
    app.include_router(structured.router)
    app.include_router(usage.router)
    app.include_router(models.router)
    app.include_router(jobs.router)
    app.include_router(documents.router)
    body_limits[documents.router.prefix] = documents.UPLOAD_BODY_LIMIT
    app.include_router(rag.router)
    app.include_router(admin.router)
    app.include_router(quality.router)
    body_limits[rag.router.prefix + "/documents"] = documents.UPLOAD_BODY_LIMIT
    return app
