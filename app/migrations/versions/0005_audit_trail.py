"""V22 : journal d'audit effectif pour les opérations d'exploitation.

Revision ID: 0005_audit_trail
Revises: 0004_retention
Create Date: 2026-12-09

``retention_purge`` et ``tenant_purge_data`` écrivent désormais une ligne
d'audit par tenant touché (actor ``exploitation``, compteurs dans ``detail``),
dans la même transaction que les suppressions : un effacement sans trace est
impossible. Métadonnées uniquement (aucun nom de fichier, aucun contenu).
"""
from __future__ import annotations

from alembic import op

revision = "0005_audit_trail"
down_revision = "0004_retention"
branch_labels = None
depends_on = None

_RETENTION = """
CREATE OR REPLACE FUNCTION retention_purge(p_jobs_days int, p_documents_days int, p_usage_days int)
RETURNS TABLE (jobs bigint, documents bigint, usage_events bigint)
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $$
DECLARE t uuid; n1 bigint; n2 bigint; n3 bigint; j bigint := 0; d bigint := 0; u bigint := 0;
BEGIN
  IF p_jobs_days < 1 OR p_documents_days < 1 OR p_usage_days < 31 THEN
    RAISE EXCEPTION 'durées de rétention trop courtes (min. 1, 1, 31 jours)';
  END IF;
  FOR t IN SELECT id FROM tenants LOOP
    PERFORM set_config('app.tenant_id', t::text, true);
    DELETE FROM jobs WHERE tenant_id = t AND status IN ('succeeded','cancelled','dead_lettered')
      AND updated_at < now() - make_interval(days => p_jobs_days);
    GET DIAGNOSTICS n1 = ROW_COUNT;
    DELETE FROM documents WHERE tenant_id = t
      AND created_at < now() - make_interval(days => p_documents_days);
    GET DIAGNOSTICS n2 = ROW_COUNT;
    DELETE FROM usage_events WHERE tenant_id = t
      AND occurred_at < now() - make_interval(days => p_usage_days);
    GET DIAGNOSTICS n3 = ROW_COUNT;
    IF n1 + n2 + n3 > 0 THEN
      INSERT INTO audit_log (tenant_id, actor, action, detail) VALUES (t, 'exploitation', 'retention.purge',
        jsonb_build_object('jobs', n1, 'documents', n2, 'usage_events', n3,
                           'days', jsonb_build_array(p_jobs_days, p_documents_days, p_usage_days)));
    END IF;
    j := j + n1; d := d + n2; u := u + n3;
  END LOOP;
  PERFORM set_config('app.tenant_id', '', true);
  RETURN QUERY SELECT j, d, u;
END $$"""

_ERASE = """
CREATE OR REPLACE FUNCTION tenant_purge_data(p_slug text)
RETURNS TABLE (jobs bigint, documents bigint)
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $$
DECLARE t uuid; j bigint; d bigint;
BEGIN
  SELECT id INTO t FROM tenants WHERE slug = p_slug;
  IF t IS NULL THEN RAISE EXCEPTION 'tenant inconnu : %', p_slug; END IF;
  PERFORM set_config('app.tenant_id', t::text, true);
  DELETE FROM jobs WHERE tenant_id = t;
  GET DIAGNOSTICS j = ROW_COUNT;
  DELETE FROM documents WHERE tenant_id = t;
  GET DIAGNOSTICS d = ROW_COUNT;
  INSERT INTO audit_log (tenant_id, actor, action, detail) VALUES (t, 'exploitation', 'tenant.erase',
    jsonb_build_object('jobs', j, 'documents', d));
  PERFORM set_config('app.tenant_id', '', true);
  RETURN QUERY SELECT j, d;
END $$"""


def upgrade() -> None:
    op.execute(_RETENTION)
    op.execute(_ERASE)


def downgrade() -> None:
    # Retour au comportement 0004 (mêmes fonctions, sans écriture d'audit).
    op.execute(_RETENTION.replace("""    IF n1 + n2 + n3 > 0 THEN
      INSERT INTO audit_log (tenant_id, actor, action, detail) VALUES (t, 'exploitation', 'retention.purge',
        jsonb_build_object('jobs', n1, 'documents', n2, 'usage_events', n3,
                           'days', jsonb_build_array(p_jobs_days, p_documents_days, p_usage_days)));
    END IF;
""", ""))
    op.execute(_ERASE.replace("""  INSERT INTO audit_log (tenant_id, actor, action, detail) VALUES (t, 'exploitation', 'tenant.erase',
    jsonb_build_object('jobs', j, 'documents', d));
""", ""))
