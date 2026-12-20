from __future__ import annotations

from contextlib import nullcontext

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .. import rag
from ..contracts import Principal, RagAnswer, RagQuery
from ..deps import require_scope
from ..documents.isolate import ExtractionFailed, extract_isolated
from ..documents.validate import MAX_BYTES, Rejected
from ..limiter import Rejected as Busy
from ..llm import ModelUnavailable
from ..rag.embed import EmbeddingUnavailable

router = APIRouter(prefix="/v1/rag", tags=["rag"])


class IngestResult(BaseModel):
    document_id: str
    chunks: int
    created: bool


def _ctx(request: Request, principal: Principal):
    engine = getattr(request.app.state, "db", None)
    embedder = getattr(request.app.state, "embedder", None)
    if engine is None or embedder is None:
        raise HTTPException(503, "rag_unavailable")
    tid = rag.tenant_uuid(engine, principal.tenant)
    if tid is None:
        raise HTTPException(403, "tenant_not_provisioned")
    return engine, embedder, tid


def _admission(request: Request, principal: Principal, *, active: bool):
    if not active:
        return nullcontext()
    return request.app.state.limiter.slot(
        principal.credential_id, application=f"{principal.tenant}/{principal.app}"
    )


@router.post("/documents", response_model=IngestResult)
async def ingest_document(request: Request, file: UploadFile = File(...),
                          collection: str = Form("default", pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$"),
                          principal: Principal = Depends(require_scope("rag:write"))) -> IngestResult:
    engine, embedder, tid = _ctx(request, principal)
    data = await file.read(MAX_BYTES + 1)
    from .documents import limiter

    plan_max = request.app.state.quotas.max_document_bytes(principal)
    if plan_max is not None and len(data) > plan_max:
        raise HTTPException(413, "plan_document_too_large")
    async with request.app.state.quotas.guard(principal, "rag_ingest") as reservation:
        try:
            async with limiter(request).slot(principal.credential_id):
                result = await run_in_threadpool(extract_isolated, data, file.filename, MAX_BYTES)
                sequential = request.app.state.settings.sequential_models
                async with _admission(request, principal, active=sequential):
                    doc_id, n, created = await run_in_threadpool(
                        rag.ingest, engine, tid, embedder, result, filename=file.filename or "document",
                        data=data, collection=collection,
                        actor=principal.credential_id, request_id=request.state.request_id)
        except Busy as exc:
            raise HTTPException(429, "busy", headers={"Retry-After": str(exc.retry_after)}) from None
        except Rejected as exc:
            raise HTTPException(413 if exc.code == "file_too_large" else 422, exc.code) from None
        except EmbeddingUnavailable:
            raise HTTPException(503, "embedding_unavailable") from None
        except (ExtractionFailed, SQLAlchemyError):
            raise HTTPException(500, "ingest_failed") from None
        if not created:
            reservation.units = 0  # document déjà ingéré : rien de plus consommé
    return IngestResult(document_id=doc_id, chunks=n, created=created)


@router.post("/query", response_model=RagAnswer)
async def query(body: RagQuery, request: Request,
                principal: Principal = Depends(require_scope("rag:read"))) -> RagAnswer:
    engine, embedder, tid = _ctx(request, principal)
    settings = request.app.state.settings
    sequential = settings.sequential_models
    estimate = len(body.question) // 3 + 2000 + min(256, settings.max_tokens_cap)
    async with request.app.state.quotas.guard(principal, "rag_query",
                                               estimate_tokens=estimate) as reservation:
        rid = request.state.request_id
        try:
            async with _admission(request, principal, active=sequential):
                hits = await run_in_threadpool(rag.search, engine, tid, embedder, body.question,
                                               collection=body.collection, top_k=body.top_k,
                                               min_score=body.min_score, mode=body.mode)
                if not hits:
                    return RagAnswer(answer=rag.INSUFFICIENT, citations=[], insufficient_information=True,
                                     request_id=rid)
                async with _admission(request, principal, active=not sequential):
                    if sequential and hasattr(embedder, "release"):
                        released = await run_in_threadpool(embedder.release)
                        decision = "embed_released" if released else "embed_still_resident"
                        metrics = request.app.state.metrics
                        metrics.route_decisions.labels("rag_answer", embedder.model, decision).inc()
                    model, out = await request.app.state.router.complete(
                        "rag_answer", rag.build_messages(body.question, hits),
                        min(256, settings.max_tokens_cap))
        except Busy as exc:
            raise HTTPException(429, exc.reason, headers={"Retry-After": str(exc.retry_after)}) from None
        except EmbeddingUnavailable:
            raise HTTPException(503, "embedding_unavailable") from None
        except ModelUnavailable:
            raise HTTPException(503, "model_unavailable") from None
        reservation.tokens = (out.prompt_tokens or 0) + (out.completion_tokens or 0)
        reservation.meta["prompt_version"] = rag.PROMPT_VERSION
    insufficient = rag.INSUFFICIENT.lower()[:60] in out.text.lower()
    issues = [] if insufficient else rag.answer_issues(body.question, out.text, hits)
    if issues:
        request.app.state.metrics.rag_ungrounded.labels(issues[0].split(":")[0]).inc()
    # Un refus ne transporte rien d'autre : le modèle pourrait y ajouter une affirmation non contrôlée.
    return RagAnswer(answer=rag.INSUFFICIENT if insufficient else out.text,
                     citations=[] if insufficient else rag.cited(out.text, hits),
                     insufficient_information=insufficient, model=model, request_id=rid,
                     prompt_version=rag.PROMPT_VERSION, grounded=None if insufficient else not issues,
                     grounding_issues=issues)


class DeleteResult(BaseModel):
    document_id: str
    deleted_chunks: int


@router.delete("/documents/{document_id}", response_model=DeleteResult)
async def delete_document(document_id: str, request: Request,
                          principal: Principal = Depends(require_scope("rag:write"))) -> DeleteResult:
    """Suppression effective du document, de ses fragments et vecteurs (V24), tracée dans l'audit."""
    engine = getattr(request.app.state, "db", None)
    if engine is None:
        raise HTTPException(503, "rag_unavailable")
    tid = rag.tenant_uuid(engine, principal.tenant)
    if tid is None:
        raise HTTPException(403, "tenant_not_provisioned")
    try:
        n = await run_in_threadpool(rag.delete_document, engine, tid, document_id,
                                    actor=principal.credential_id, request_id=request.state.request_id)
    except SQLAlchemyError:
        raise HTTPException(500, "delete_failed") from None
    if n is None:
        raise HTTPException(404, "document_not_found")
    return DeleteResult(document_id=document_id, deleted_chunks=n)
