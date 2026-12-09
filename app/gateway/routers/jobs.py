from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from ..contracts import JobCreate, JobType, JobView, Principal
from ..deps import require_scope
from ..queue import JobQueue, QueueFull

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

# Types desactives sur le VPS actuel (V08/V09 non qualifies).
DISABLED_TYPES = {JobType.STT, JobType.TTS, JobType.VISION}


def queue(request: Request) -> JobQueue:
    q = getattr(request.app.state, "queue", None)
    if q is None:
        raise HTTPException(503, "queue_unavailable")
    return q


@router.post("", response_model=JobView, status_code=202)
async def create_job(body: JobCreate, request: Request, response: Response,
                     principal: Principal = Depends(require_scope("jobs:write")),
                     q: JobQueue = Depends(queue)) -> JobView:
    if body.type in DISABLED_TYPES:
        raise HTTPException(400, "job_type_disabled")
    quotas = request.app.state.quotas
    # Le plan fixe la priorité la plus urgente autorisée (0 = la plus urgente).
    floor = quotas.priority_floor(principal)
    if body.priority < floor:
        body = body.model_copy(update={"priority": floor})
    async with quotas.guard(
            principal, f"job:{body.type.value}", idempotency_key=body.idempotency_key) as reservation:
        try:
            job, created = await run_in_threadpool(q.enqueue, principal.tenant, body)
        except QueueFull:
            raise HTTPException(429, "too_many_active_jobs", headers={"Retry-After": "30"}) from None
        except RedisError:
            raise HTTPException(503, "queue_unavailable") from None
        if not created:
            # Rejeu idempotent : le travail existe déjà, il ne consomme rien de plus.
            reservation.units = 0
            response.status_code = 200
    return job


@router.get("/{job_id}", response_model=JobView)
def get_job(job_id: str, principal: Principal = Depends(require_scope("jobs:read")),
            q: JobQueue = Depends(queue)) -> JobView:
    job = q.get(principal.tenant, job_id)
    if job is None:
        raise HTTPException(404, "not_found")
    return job


@router.delete("/{job_id}", response_model=JobView)
def cancel_job(job_id: str, principal: Principal = Depends(require_scope("jobs:write")),
               q: JobQueue = Depends(queue)) -> JobView:
    job = q.cancel(principal.tenant, job_id)
    if job is None:
        raise HTTPException(404, "not_found")
    return job
