"""GET /metrics : format Prometheus, protégé par le scope ``metrics:read``.

Le collecteur (Prometheus local) présente une clé dédiée qui n'a que ce scope.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.exceptions import RedisError

from ..contracts import Principal
from ..deps import require_scope

router = APIRouter(tags=["metrics"])


@router.get("/metrics", response_class=Response)
def metrics(request: Request, _: Principal = Depends(require_scope("metrics:read"))) -> Response:
    m = request.app.state.metrics
    q = getattr(request.app.state, "queue", None)
    if q is not None:
        try:
            for state, n in q.stats().items():
                m.queue_depth.labels(state=state).set(n)
        except RedisError:
            pass  # la file indisponible se voit dans /readyz, pas ici
    return Response(generate_latest(m.registry), media_type=CONTENT_TYPE_LATEST)
