"""V03 persistance PostgreSQL.

Toute requete metier passe par ``tenant_tx`` qui positionne
``app.tenant_id`` pour la duree de la transaction (SET LOCAL) : la RLS
PostgreSQL filtre alors les lignes, meme si le code applicatif oublie un
``WHERE tenant_id``. C'est la seconde barriere, pas la seule.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, create_engine, text


def make_engine(url: str, pool_size: int = 5) -> Engine:
    return create_engine(url, pool_size=pool_size, max_overflow=2, pool_pre_ping=True,
                         pool_recycle=1800, connect_args={"connect_timeout": 5})


@contextmanager
def tenant_tx(engine: Engine, tenant_id: uuid.UUID | str) -> Iterator[Connection]:
    tid = str(uuid.UUID(str(tenant_id)))  # valide le format avant tout envoi
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        yield conn


@dataclass(frozen=True)
class DbPrincipal:
    credential_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant: str
    app: str
    scopes: frozenset[str]


def lookup_credential(engine: Engine, key_sha256: str) -> DbPrincipal | None:
    with engine.begin() as conn:
        row = conn.execute(text("SELECT * FROM auth_lookup(:h)"), {"h": key_sha256}).first()
    if row is None:
        return None
    return DbPrincipal(row.credential_id, row.tenant_id, row.tenant_slug, row.app_slug,
                       frozenset(row.scopes))


def audit(conn: Connection, actor: str, action: str, target: str | None = None,
          request_id: str | None = None, detail: str = "{}") -> None:
    """Ecrit une ligne d'audit dans la transaction du tenant courant."""
    conn.execute(
        text("INSERT INTO audit_log (tenant_id, actor, action, target, request_id, detail) "
             "VALUES (current_setting('app.tenant_id')::uuid, :a, :ac, :t, :r, CAST(:d AS jsonb))"),
        {"a": actor, "ac": action, "t": target, "r": request_id, "d": detail},
    )
