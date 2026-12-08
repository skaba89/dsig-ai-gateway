"""V13 : rétention des données et effacement par tenant.

Revision ID: 0004_retention
Revises: 0002_rag_support
Create Date: 2026-12-08

- ``retention_purge(jobs_days, documents_days, usage_days)`` : supprime, pour
  tous les tenants, les travaux terminés, les documents (et leurs chunks, en
  cascade) et les évènements d'usage plus anciens que la durée donnée.
  Durées minimales imposées (1, 1, 31 jours) : pas de purge totale accidentelle.
- ``tenant_purge_data(tenant_slug)`` : effacement des documents, chunks et
  travaux d'un tenant (fin de contrat, demande d'effacement). L'usage
  (facturation) et le journal d'audit (append-only) sont conservés.
- Exécutables UNIQUEMENT par le propriétaire (exploitation), jamais par
  ``dsig_app`` : une clé applicative compromise ne peut pas effacer de données.

Note : 0003 (V12, historique d'usage) et 0004 sont développées en parallèle ;
l'ordre final est fixé à l'intégration (cette révision se rebase sur la tête).
"""
from __future__ import annotations

from alembic import op

revision = "0004_retention"
down_revision = "0002_rag_support"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Chaque suppression se fait tenant par tenant avec app.tenant_id positionné :
    # la fonction reste correcte même si le propriétaire n'est pas superutilisateur
    # (FORCE ROW LEVEL SECURITY s'applique alors à lui aussi).
    op.execute("""
    CREATE FUNCTION retention_purge(p_jobs_days int, p_documents_days int, p_usage_days int)
    RETURNS TABLE (jobs bigint, documents bigint, usage_events bigint)
    LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $$
    DECLARE t uuid; n bigint; j bigint := 0; d bigint := 0; u bigint := 0;
    BEGIN
      IF p_jobs_days < 1 OR p_documents_days < 1 OR p_usage_days < 31 THEN
        RAISE EXCEPTION 'durées de rétention trop courtes (min. 1, 1, 31 jours)';
      END IF;
      FOR t IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', t::text, true);
        DELETE FROM jobs WHERE tenant_id = t AND status IN ('succeeded','cancelled','dead_lettered')
          AND updated_at < now() - make_interval(days => p_jobs_days);
        GET DIAGNOSTICS n = ROW_COUNT; j := j + n;
        DELETE FROM documents WHERE tenant_id = t
          AND created_at < now() - make_interval(days => p_documents_days);
        GET DIAGNOSTICS n = ROW_COUNT; d := d + n;
        DELETE FROM usage_events WHERE tenant_id = t
          AND occurred_at < now() - make_interval(days => p_usage_days);
        GET DIAGNOSTICS n = ROW_COUNT; u := u + n;
      END LOOP;
      PERFORM set_config('app.tenant_id', '', true);
      RETURN QUERY SELECT j, d, u;
    END $$""")
    op.execute("""
    CREATE FUNCTION tenant_purge_data(p_slug text)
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
      PERFORM set_config('app.tenant_id', '', true);
      RETURN QUERY SELECT j, d;
    END $$""")
    for fn in ("retention_purge(int, int, int)", "tenant_purge_data(text)"):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tenant_purge_data(text)")
    op.execute("DROP FUNCTION IF EXISTS retention_purge(int, int, int)")
