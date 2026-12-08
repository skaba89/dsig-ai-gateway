"""POST /v1/documents/extract : extraction synchrone, bornee, isolee.

Une seule extraction a la fois sur le VPS (CPU partage) ; au-dela de la file
courte, 429. Le contenu du document n'est jamais journalise.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from ..contracts import OcrResult, Principal
from ..deps import require_scope
from ..documents.isolate import ExtractionFailed, extract_isolated
from ..documents.validate import MAX_BYTES, Rejected
from ..limiter import InferenceLimiter
from ..limiter import Rejected as Busy

router = APIRouter(prefix="/v1/documents", tags=["documents"])
# Marge pour l'enveloppe multipart autour du fichier.
UPLOAD_BODY_LIMIT = MAX_BYTES + 64 * 1024


def limiter(request: Request) -> InferenceLimiter:
    lim = getattr(request.app.state, "ocr_limiter", None)
    if lim is None:
        lim = request.app.state.ocr_limiter = InferenceLimiter(0, max_waiters=2, max_wait_s=60)
    return lim


@router.post("/extract", response_model=OcrResult)
async def extract_document(
    request: Request,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_scope("documents:write")),
) -> OcrResult:
    data = await file.read(MAX_BYTES + 1)
    plan_max = request.app.state.quotas.max_document_bytes(principal)
    if plan_max is not None and len(data) > plan_max:
        raise HTTPException(413, "plan_document_too_large")
    async with request.app.state.quotas.guard(principal, "document") as reservation:
        try:
            async with limiter(request).slot(principal.credential_id):
                result = await run_in_threadpool(extract_isolated, data, file.filename, MAX_BYTES)
        except Busy as exc:
            raise HTTPException(429, "busy", headers={"Retry-After": str(exc.retry_after)}) from None
        except Rejected as exc:
            status = 413 if exc.code in {"file_too_large", "too_many_pages", "image_too_large"} else 422
            raise HTTPException(status, exc.code) from None
        except ExtractionFailed:
            raise HTTPException(500, "extraction_failed") from None
        reservation.meta["pages"] = str(len(result.pages))
    return result
