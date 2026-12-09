"""Copie le flux Valkey ``usage:events`` vers PostgreSQL (table usage_events).

Usage : python -m gateway.quotas.flush [--batch 500]
(timer systemd ou cron toutes les minutes). Idempotent : un évènement déjà
copié (même event_id pour le même tenant) est ignoré ; le flux n'est taillé
qu'après validation de la transaction PostgreSQL.
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from redis import Redis
from sqlalchemy import Engine, text

from ..db import tenant_tx
from . import STREAM

CURSOR = "usage:flushed"


def _s(v: bytes | str | None) -> str | None:
    return v.decode() if isinstance(v, bytes) else v


def flush(r: Redis, engine: Engine, batch: int = 500) -> dict[str, int]:
    last = _s(r.get(CURSOR)) or "0-0"
    entries = r.xrange(STREAM, min=f"({last}" if last != "0-0" else "-", count=batch)
    copied = skipped = 0
    tenants: dict[str, str | None] = {}
    for eid, fields in entries:
        eid = _s(eid)
        f = {_s(k): _s(v) for k, v in fields.items()}
        slug = f["tenant"]
        if slug not in tenants:
            with engine.begin() as conn:
                tenants[slug] = conn.execute(text("SELECT tenant_id_for_slug(:s)"), {"s": slug}).scalar()
        tid = tenants[slug]
        if tid is None:
            skipped += 1  # tenant non provisionné en base : compté dans Valkey seulement
        else:
            with tenant_tx(engine, tid) as conn:
                res = conn.execute(text(
                    "INSERT INTO usage_events (tenant_id, app, kind, units, tokens, model, prompt_version, "
                    "request_id, event_id, occurred_at) VALUES (current_setting('app.tenant_id')::uuid, "
                    ":app, :kind, :units, :tokens, :model, :pv, :rid, :eid, :at) "
                    "ON CONFLICT (tenant_id, event_id) DO NOTHING"),
                    {"app": f.get("app"), "kind": f["kind"], "units": int(f.get("units", 1)),
                     "tokens": int(f.get("tokens", 0)), "model": f.get("model"),
                     "pv": f.get("prompt_version"), "rid": f.get("request_id"), "eid": eid,
                     "at": datetime.fromtimestamp(float(f["ts"]), UTC)})
                copied += res.rowcount
        r.set(CURSOR, eid)
        last = eid
    if entries:
        r.xtrim(STREAM, minid=last, approximate=False)
    return {"read": len(entries), "copied": copied, "skipped": skipped}


def main() -> None:
    import os

    from ..config import Settings
    from ..db import make_engine

    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=500)
    a = ap.parse_args()
    s = Settings.from_env()
    if not (s.redis_url and s.database_url):
        raise SystemExit("REDIS_URL et DATABASE_URL requis")
    print(json.dumps(flush(Redis.from_url(os.environ["REDIS_URL"]), make_engine(s.database_url), a.batch)))


if __name__ == "__main__":
    main()
