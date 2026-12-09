"""V27 : traçabilité durable des workflows et rétention bornée du journal d'audit.

Revision ID: 0007_workflow_audit
Revises: 0006_rag_hybrid
Create Date: 2026-12-09

- Index unique partiel : un seul ``workflow.started``, ``workflow.decision`` et
  ``workflow.cancelled`` par (tenant, exécution, étape). Une reprise est idempotente
  et une seconde décision différente sur la même étape est impossible, même si
  l'état Valkey a disparu entre-temps.
- Index de lecture de l'historique d'une exécution.
- Rétention configurable : ``audit_log`` reste en ajout seul (UPDATE toujours
  refusé ; ``dsig_app`` n'a ni UPDATE ni DELETE). Seule ``audit_retention_purge``,
  exécutée par le propriétaire, peut supprimer des lignes plus anciennes que la
  durée demandée, avec un plancher de 365 jours, et elle trace chaque purge.
"""
from __future__ import annotations

from alembic import op

revision = "0007_workflow_audit"
down_revision = "0006_rag_hybrid"
branch_labels = None
depends_on = None

# Plancher de rétention, écrit en littéral dans le SQL ci-dessous (pas de SQL construit).
# tests/unit/test_migrations_chain.py vérifie la cohérence des trois occurrences.
MIN_DAYS = 365

_IMMUTABLE_V1 = """
CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$"""

_IMMUTABLE_V2 = """
CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text := current_setting('app.audit_retention_days', true);
BEGIN
  -- Seule exception : suppression d'une ligne plus ancienne que la rétention
  -- positionnée (localement) par audit_retention_purge. UPDATE toujours refusé.
  -- Le paramètre de session peut être posé par n'importe qui : il n'ouvre rien seul,
  -- car seul le propriétaire a le droit DELETE (dsig_app : SELECT, INSERT).
  IF TG_OP = 'DELETE' AND d ~ '^[0-9]{1,6}$' AND d::int >= 365 THEN
    -- OLD n'est lu que pour une suppression ligne à ligne (jamais pour TRUNCATE).
    IF OLD.occurred_at < now() - make_interval(days => d::int) THEN
      RETURN OLD;
    END IF;
  END IF;
  RAISE EXCEPTION 'audit_log is append-only';
END $$"""

_PURGE = """
CREATE FUNCTION audit_retention_purge(p_days int) RETURNS bigint
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $$
DECLARE t uuid; n bigint; total bigint := 0;
BEGIN
  IF p_days IS NULL OR p_days < 365 THEN
    RAISE EXCEPTION 'rétention du journal d''audit trop courte (min. 365 jours)';
  END IF;
  PERFORM set_config('app.audit_retention_days', p_days::text, true);
  FOR t IN SELECT id FROM tenants LOOP
    PERFORM set_config('app.tenant_id', t::text, true);
    DELETE FROM audit_log WHERE tenant_id = t AND occurred_at < now() - make_interval(days => p_days);
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n > 0 THEN
      INSERT INTO audit_log (tenant_id, actor, action, detail) VALUES (t, 'exploitation',
        'audit.retention_purge', jsonb_build_object('rows', n, 'days', p_days));
    END IF;
    total := total + n;
  END LOOP;
  PERFORM set_config('app.audit_retention_days', '', true);
  PERFORM set_config('app.tenant_id', '', true);
  RETURN total;
END $$"""


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX audit_workflow_unique ON audit_log "
        "(tenant_id, action, (detail->>'run_id'), (detail->>'step_id')) "
        "WHERE action IN ('workflow.started', 'workflow.decision', 'workflow.cancelled')"
    )
    op.execute(
        "CREATE INDEX audit_workflow_run ON audit_log (tenant_id, (detail->>'run_id')) "
        "WHERE action LIKE 'workflow.%'"
    )
    op.execute(_IMMUTABLE_V2)
    # TRUNCATE contourne les triggers de ligne : refusé par un trigger d'instruction.
    op.execute("CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
               "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_immutable()")
    op.execute(_PURGE)
    op.execute("REVOKE ALL ON FUNCTION audit_retention_purge(int) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS audit_retention_purge(int)")
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    op.execute(_IMMUTABLE_V1)
    op.execute("DROP INDEX IF EXISTS audit_workflow_run")
    op.execute("DROP INDEX IF EXISTS audit_workflow_unique")
