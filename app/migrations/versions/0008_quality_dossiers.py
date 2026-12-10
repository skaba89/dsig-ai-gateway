"""Immutable application-scoped quality dossier versions."""
from alembic import op

revision = "0008_quality_dossiers"
down_revision = "0007_workflow_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE quality_dossiers (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            app_slug text NOT NULL,
            reference text NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            policy_id text NOT NULL,
            digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
            input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
            submitted_by text NOT NULL,
            submitted_at timestamptz NOT NULL DEFAULT now(),
            assessment jsonb NOT NULL CONSTRAINT quality_assessment_object CHECK (jsonb_typeof(assessment) = 'object'),
            UNIQUE (tenant_id, app_slug, reference, version),
            FOREIGN KEY (tenant_id, app_slug) REFERENCES applications(tenant_id, slug)
        )
    """)
    op.execute("ALTER TABLE quality_dossiers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE quality_dossiers FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY quality_dossier_scope ON quality_dossiers
        USING (
            tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
            AND app_slug = current_setting('app.quality_app', true)
        )
    """)
    op.execute("GRANT SELECT, INSERT ON quality_dossiers TO dsig_app")
    op.execute("""
        CREATE FUNCTION quality_dossier_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            RAISE EXCEPTION 'quality_dossiers is immutable';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER quality_dossier_no_updates
        BEFORE UPDATE OR TRUNCATE ON quality_dossiers
        FOR EACH STATEMENT EXECUTE FUNCTION quality_dossier_immutable()
    """)


def downgrade() -> None:
    op.execute("DROP TABLE quality_dossiers")
    op.execute("DROP FUNCTION IF EXISTS quality_dossier_immutable()")
