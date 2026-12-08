"""V12 : historique de consommation persistant.

Revision ID: 0003_usage_history
Revises: 0002_rag_support
Create Date: 2026-12-08

Les évènements d'usage naissent dans le flux Valkey ``usage:events`` (sur le
chemin de la requête, sans base) puis sont copiés ici par
``python -m gateway.quotas.flush``. ``event_id`` (identifiant du flux) est
unique par tenant : une copie rejouée n'ajoute rien (idempotence).
Aucune colonne ne contient de contenu client (ni prompt, ni document).
"""
from __future__ import annotations

from alembic import op

revision = "0003_usage_history"
down_revision = "0002_rag_support"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE usage_events
      ADD COLUMN app            text CHECK (app IS NULL OR app ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
      ADD COLUMN units          int NOT NULL DEFAULT 1 CHECK (units >= 0),
      ADD COLUMN model          text CHECK (model IS NULL OR length(model) <= 64),
      ADD COLUMN prompt_version text CHECK (prompt_version IS NULL OR length(prompt_version) <= 64),
      ADD COLUMN request_id     text CHECK (request_id IS NULL OR length(request_id) <= 64),
      ADD COLUMN event_id       text CHECK (event_id IS NULL OR event_id ~ '^[0-9]+-[0-9]+$')""")
    op.execute("CREATE UNIQUE INDEX usage_event_id ON usage_events (tenant_id, event_id)")
    op.execute("CREATE INDEX usage_tenant_app_time ON usage_events (tenant_id, app, occurred_at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS usage_tenant_app_time")
    op.execute("DROP INDEX IF EXISTS usage_event_id")
    op.execute("""ALTER TABLE usage_events DROP COLUMN IF EXISTS event_id,
      DROP COLUMN IF EXISTS request_id, DROP COLUMN IF EXISTS prompt_version,
      DROP COLUMN IF EXISTS model, DROP COLUMN IF EXISTS units, DROP COLUMN IF EXISTS app""")
