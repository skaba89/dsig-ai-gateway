"""V03 schema initial : multi-tenant, RLS, pgvector, audit append-only.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-08

Modele de securite :
- les migrations tournent avec le role proprietaire (POSTGRES_USER) ;
- l'application se connecte avec ``dsig_app`` : non proprietaire, sans
  BYPASSRLS, droits minimaux table par table ;
- chaque table metier est filtree par ``app.tenant_id`` (SET LOCAL par
  transaction) ; sans tenant positionne, aucune ligne n'est visible ;
- FORCE ROW LEVEL SECURITY sur les tables de donnees (sans effet si le
  proprietaire est superutilisateur : la garantie porte sur dsig_app) ;
- les cles d'acces ne sont lisibles que via la fonction SECURITY DEFINER
  ``auth_lookup`` (le role applicatif n'a aucun SELECT sur credentials).
"""
from __future__ import annotations

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
# FORCE (s'applique aussi au proprietaire non superutilisateur) sur les tables
# de donnees ; pas sur tenants/applications, lues par auth_lookup (DEFINER).
FORCED = ("jobs", "documents", "document_chunks", "quotas", "usage_events", "audit_log")
RLS_TABLES = ("applications", "jobs", "documents", "document_chunks", "quotas",
              "usage_events", "audit_log")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dsig_app') THEN
        CREATE ROLE dsig_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
      END IF;
    END $$""")

    op.execute("""
    CREATE TABLE tenants (
      id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      slug        text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
      name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
      status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
      created_at  timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("""
    CREATE TABLE applications (
      id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      slug        text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
      name        text NOT NULL,
      created_at  timestamptz NOT NULL DEFAULT now(),
      UNIQUE (tenant_id, slug),
      UNIQUE (tenant_id, id)
    )""")
    op.execute("""
    CREATE TABLE credentials (
      id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      application_id  uuid NOT NULL,
      key_sha256      char(64) NOT NULL UNIQUE CHECK (key_sha256 ~ '^[0-9a-f]{64}$'),
      scopes          text[] NOT NULL DEFAULT ARRAY['chat'],
      created_at      timestamptz NOT NULL DEFAULT now(),
      disabled_at     timestamptz,
      FOREIGN KEY (tenant_id, application_id) REFERENCES applications(tenant_id, id)
    )""")
    op.execute("""
    CREATE TABLE models (
      name          text PRIMARY KEY,
      kind          text NOT NULL CHECK (kind IN ('chat','embedding','ocr','stt','tts','vision','ml')),
      licence       text NOT NULL,
      commercial_ok boolean NOT NULL,
      dimensions    int CHECK (dimensions IS NULL OR dimensions BETWEEN 1 AND 4096),
      qualified_at  timestamptz,
      enabled       boolean NOT NULL DEFAULT false,
      CHECK (NOT enabled OR commercial_ok)
    )""")
    op.execute("""
    CREATE TABLE jobs (
      id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      type             text NOT NULL CHECK (type IN ('ocr','rag_ingest','ml_forecast','ml_classify',
                         'ml_anomaly','ml_optimize','stt','tts','vision')),
      status           text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded',
                         'failed','cancelled','dead_lettered')),
      priority         smallint NOT NULL DEFAULT 5 CHECK (priority BETWEEN 0 AND 9),
      payload          jsonb NOT NULL DEFAULT '{}'::jsonb,
      result           jsonb,
      error            text,
      attempts         smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
      max_attempts     smallint NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 10),
      idempotency_key  text CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 8 AND 128),
      expires_at       timestamptz NOT NULL DEFAULT now() + interval '1 day',
      created_at       timestamptz NOT NULL DEFAULT now(),
      updated_at       timestamptz NOT NULL DEFAULT now(),
      CHECK (attempts <= max_attempts),
      UNIQUE (tenant_id, idempotency_key)
    )""")
    op.execute("CREATE INDEX jobs_tenant_status ON jobs (tenant_id, status, priority, created_at)")
    op.execute("CREATE INDEX jobs_expires ON jobs (expires_at) WHERE status IN ('succeeded','cancelled','dead_lettered')")

    op.execute("""
    CREATE TABLE documents (
      id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      collection   text NOT NULL DEFAULT 'default' CHECK (collection ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
      filename     text NOT NULL CHECK (length(filename) BETWEEN 1 AND 255),
      mime_type    text NOT NULL,
      size_bytes   bigint NOT NULL CHECK (size_bytes BETWEEN 1 AND 52428800),
      sha256       char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
      status       text NOT NULL DEFAULT 'received' CHECK (status IN ('received','processing','ready','rejected','failed')),
      created_at   timestamptz NOT NULL DEFAULT now(),
      UNIQUE (tenant_id, sha256),
      UNIQUE (tenant_id, id)
    )""")
    op.execute("""
    CREATE TABLE document_chunks (
      id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id        uuid NOT NULL,
      document_id      uuid NOT NULL,
      ordinal          int NOT NULL CHECK (ordinal >= 0),
      page             int CHECK (page IS NULL OR page >= 1),
      content          text NOT NULL CHECK (length(content) BETWEEN 1 AND 20000),
      embedding_model  text NOT NULL REFERENCES models(name),
      embedding        vector NOT NULL,
      created_at       timestamptz NOT NULL DEFAULT now(),
      -- tenant du chunk = tenant du document (FK composite) : pas de fuite par jointure.
      FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE,
      UNIQUE (document_id, embedding_model, ordinal)
    )""")
    # Index HNSW partiels par modele (dimensions differentes) : BGE-M3 1024, e5-small 384.
    op.execute("""CREATE INDEX chunks_hnsw_bge_m3 ON document_chunks
      USING hnsw ((embedding::vector(1024)) vector_cosine_ops) WHERE embedding_model = 'bge-m3'""")
    op.execute("""CREATE INDEX chunks_hnsw_e5_small ON document_chunks
      USING hnsw ((embedding::vector(384)) vector_cosine_ops) WHERE embedding_model = 'multilingual-e5-small'""")
    op.execute("CREATE INDEX chunks_tenant_doc ON document_chunks (tenant_id, document_id)")

    op.execute("""
    CREATE TABLE quotas (
      tenant_id          uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      period             text NOT NULL CHECK (period IN ('day','month')),
      max_requests       int  NOT NULL CHECK (max_requests >= 0),
      max_tokens         bigint NOT NULL CHECK (max_tokens >= 0),
      max_upload_bytes   bigint NOT NULL CHECK (max_upload_bytes >= 0),
      PRIMARY KEY (tenant_id, period)
    )""")
    op.execute("""
    CREATE TABLE usage_events (
      id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      kind         text NOT NULL,
      tokens       int NOT NULL DEFAULT 0 CHECK (tokens >= 0),
      bytes        bigint NOT NULL DEFAULT 0 CHECK (bytes >= 0),
      occurred_at  timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX usage_tenant_time ON usage_events (tenant_id, occurred_at)")
    op.execute("""
    CREATE TABLE audit_log (
      id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
      actor        text NOT NULL,
      action       text NOT NULL,
      target       text,
      request_id   text,
      detail       jsonb NOT NULL DEFAULT '{}'::jsonb,
      occurred_at  timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX audit_tenant_time ON audit_log (tenant_id, occurred_at)")
    # Append-only meme pour le proprietaire : toute modification leve une erreur.
    op.execute("""
    CREATE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$""")
    op.execute("""CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
      FOR EACH ROW EXECUTE FUNCTION audit_log_immutable()""")

    # --- RLS --------------------------------------------------------------
    for t in RLS_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        if t in FORCED:
            op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING (tenant_id = {TENANT}) "
                   f"WITH CHECK (tenant_id = {TENANT})")
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_self ON tenants USING (id = {TENANT})")
    # credentials : RLS active sans politique pour dsig_app => aucun acces direct.
    op.execute("ALTER TABLE credentials ENABLE ROW LEVEL SECURITY")

    # --- droits minimaux ----------------------------------------------------
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO dsig_app")
    op.execute("GRANT SELECT ON tenants, applications, models, quotas TO dsig_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON jobs, documents TO dsig_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON document_chunks TO dsig_app")
    op.execute("GRANT SELECT, INSERT ON usage_events, audit_log TO dsig_app")

    # --- resolution des cles sans exposer la table --------------------------
    op.execute("""
    CREATE FUNCTION auth_lookup(p_key_sha256 text)
    RETURNS TABLE (credential_id uuid, tenant_id uuid, tenant_slug text, app_slug text, scopes text[])
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
      SELECT c.id, t.id, t.slug, a.slug, c.scopes
      FROM credentials c
      JOIN tenants t ON t.id = c.tenant_id
      JOIN applications a ON a.id = c.application_id
      WHERE c.key_sha256 = p_key_sha256 AND c.disabled_at IS NULL AND t.status = 'active'
    $$""")
    op.execute("REVOKE ALL ON FUNCTION auth_lookup(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_lookup(text) TO dsig_app")

    op.execute("""
    INSERT INTO models (name, kind, licence, commercial_ok, dimensions, enabled) VALUES
      ('qwen3:0.6b', 'chat', 'Apache-2.0', true, NULL, true),
      ('qwen3:1.7b', 'chat', 'Apache-2.0', true, NULL, false),
      ('bge-m3', 'embedding', 'MIT', true, 1024, false),
      ('multilingual-e5-small', 'embedding', 'MIT', true, 384, false)""")


def downgrade() -> None:
    for obj in ("FUNCTION IF EXISTS auth_lookup(text)",
                "TABLE IF EXISTS audit_log", "FUNCTION IF EXISTS audit_log_immutable()",
                "TABLE IF EXISTS usage_events", "TABLE IF EXISTS quotas",
                "TABLE IF EXISTS document_chunks", "TABLE IF EXISTS documents",
                "TABLE IF EXISTS jobs", "TABLE IF EXISTS models", "TABLE IF EXISTS credentials",
                "TABLE IF EXISTS applications", "TABLE IF EXISTS tenants"):
        op.execute(f"DROP {obj} CASCADE")
    # Le role dsig_app et les extensions sont conserves (partages, non destructif).
