"""Shared FastAPI dependencies. Every authenticated route uses
``require_scope`` so that tenant resolution is uniform across lots."""
from __future__ import annotations

from fastapi import Header, HTTPException, Request

from .auth import AuthError
from .contracts import Principal


def require_scope(scope: str):
    def dependency(request: Request, authorization: str | None = Header(default=None)) -> Principal:
        try:
            principal = request.app.state.keys.authenticate(authorization)
        except AuthError:
            raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"}) from None
        except ValueError:
            # Corrupt key file: fail closed.
            raise HTTPException(503, "key_store_invalid") from None
        if not principal.allows(scope):
            raise HTTPException(403, "forbidden")
        request.state.tenant = principal.tenant
        return principal

    return dependency
