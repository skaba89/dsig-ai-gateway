"""Recalcule les vecteurs d'un document à partir de ses fragments persistés."""
from __future__ import annotations

import argparse
import json
import math
import re
import uuid

import httpx
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..config import Settings
from ..db import audit, make_engine, tenant_tx
from . import tenant_uuid
from .embed import Embedder, OllamaEmbedder

MAX_CHUNKS = 1024
BATCH_SIZE = 16
_DOC = "SELECT status, xmin::text AS version FROM documents WHERE tenant_id = :t AND id = :d"
_SNAPSHOT = text(
    "SELECT id, ordinal, page, content, created_at, "
    "vector_dims(embedding) AS dimensions, xmin::text AS version "
    "FROM document_chunks WHERE tenant_id = :t AND document_id = :d AND embedding_model = :m "
    "ORDER BY ordinal LIMIT :n"
)
_DELETE = text(
    "DELETE FROM document_chunks WHERE tenant_id = :t AND document_id = :d AND embedding_model = :m"
)
_INSERT = text(
    "INSERT INTO document_chunks (id, tenant_id, document_id, ordinal, page, content, "
    "created_at, embedding_model, embedding) "
    "VALUES (:id, :t, :d, :ordinal, :page, :content, :created_at, :m, CAST(:embedding AS vector))"
)


class ReindexError(Exception):
    """Opération refusée, sans remplacement de fragments."""


def _document(conn: Connection, scope: dict, *, write: bool):
    query = text(_DOC + (" FOR UPDATE" if write else " FOR KEY SHARE"))
    return conn.execute(query, scope).first()


def _encode(embedder: Embedder, contents: list[str]) -> list[str]:
    encoded = []
    for offset in range(0, len(contents), BATCH_SIZE):
        batch = contents[offset:offset + BATCH_SIZE]
        vectors = embedder.embed(batch)
        if len(vectors) != len(batch):
            raise ReindexError("embedding_count_mismatch")
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != embedder.dimensions or not all(
                type(value) in (float, int) and -3.4e38 <= value <= 3.4e38 and math.isfinite(value)
                for value in vector
            ) or not any(abs(value) >= 1e-45 for value in vector):
                raise ReindexError("invalid_embedding")
            encoded.append(json.dumps(vector, separators=(",", ":"), allow_nan=False))
    return encoded


def reindex_document(
    engine: Engine, tenant_id: uuid.UUID, embedder: Embedder, document_id: uuid.UUID, *,
    actor: str, request_id: str | None = None,
) -> int | None:
    """Remplace les vecteurs du modèle courant et préserve les identifiants de citation."""
    scope = {"t": tenant_id, "d": document_id, "m": embedder.model, "n": MAX_CHUNKS + 1}
    with tenant_tx(engine, tenant_id) as conn:
        original = _document(conn, scope, write=False)
        if original is None:
            return None
        if original.status != "ready":
            raise ReindexError("document_not_ready")
        snapshot = conn.execute(_SNAPSHOT, scope).mappings().all()
    if not snapshot:
        raise ReindexError("no_chunks_for_embedding_model")
    if len(snapshot) > MAX_CHUNKS:
        raise ReindexError("too_many_chunks")
    if any(row["dimensions"] != embedder.dimensions for row in snapshot):
        raise ReindexError("embedding_dimensions_mismatch")

    encoded = _encode(embedder, [row["content"] for row in snapshot])
    with tenant_tx(engine, tenant_id) as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        current = _document(conn, scope, write=True)
        if current is None:
            return None
        if current != original or conn.execute(_SNAPSHOT, scope).mappings().all() != snapshot:
            raise ReindexError("document_changed_retry")
        conn.execute(_DELETE, scope)
        conn.execute(_INSERT, [
            {**scope, **row, "embedding": vector}
            for row, vector in zip(snapshot, encoded, strict=True)
        ])
        audit(conn, actor, "document.reindex", target=str(document_id), request_id=request_id,
              detail=json.dumps({"chunks": len(snapshot), "embedding_model": embedder.model}))
    return len(snapshot)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, help="slug du tenant")
    parser.add_argument("--document", required=True, type=uuid.UUID, help="UUID du document")
    parser.add_argument("--actor", required=True, help="identifiant de l'opérateur pour le journal d'audit")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]{1,119}", args.actor):
        parser.error("identifiant d'opérateur invalide")
    settings = Settings.from_env()
    if not settings.database_url or not settings.embed_model:
        parser.error("DATABASE_URL et EMBED_MODEL sont requis")

    engine = make_engine(settings.database_url)
    embedder = OllamaEmbedder(settings.ollama_url, settings.embed_model, settings.embed_dimensions,
                              settings.embed_ollama_name)
    request_id = uuid.uuid4().hex
    try:
        tenant = tenant_uuid(engine, args.tenant)
        result = None if tenant is None else reindex_document(
            engine, tenant, embedder, args.document, actor=args.actor, request_id=request_id,
        )
    except ReindexError as exc:
        print(json.dumps({"error": str(exc), "request_id": request_id}))
        return 2
    except (SQLAlchemyError, httpx.HTTPError, ValueError, KeyError):
        print(json.dumps({"error": "reindex_failed", "request_id": request_id}))
        return 2
    finally:
        embedder.close()
        engine.dispose()
    if result is None:
        print(json.dumps({"error": "document_not_found", "request_id": request_id}))
        return 1
    print(json.dumps({"document_id": str(args.document), "chunks": result, "request_id": request_id}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
