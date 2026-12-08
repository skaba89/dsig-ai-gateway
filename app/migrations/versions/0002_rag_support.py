"""V06 : resolution tenant par slug + modele d'embedding de test.

Revision ID: 0002_rag_support
Revises: 0001_initial
Create Date: 2026-12-08

- ``tenant_id_for_slug`` : la passerelle authentifie par fichier de cles
  (slug) ; elle a besoin de l'UUID pour positionner app.tenant_id. Fonction
  SECURITY DEFINER limitee aux tenants actifs.
- ``dsig-hash-384`` : embedding lexical deterministe utilise UNIQUEMENT par
  les tests (jamais active : enabled=false). Il permet de tester la chaine
  RAG sans telecharger de modele ; il ne qualifie pas la pertinence semantique.
"""
from __future__ import annotations

from alembic import op

revision = "0002_rag_support"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE FUNCTION tenant_id_for_slug(p_slug text) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
      SELECT id FROM tenants WHERE slug = p_slug AND status = 'active'
    $$""")
    op.execute("REVOKE ALL ON FUNCTION tenant_id_for_slug(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION tenant_id_for_slug(text) TO dsig_app")
    op.execute("""INSERT INTO models (name, kind, licence, commercial_ok, dimensions, enabled)
                  VALUES ('dsig-hash-384', 'embedding', 'internal-test-only', true, 384, false)""")
    op.execute("""CREATE INDEX chunks_hnsw_hash_384 ON document_chunks
      USING hnsw ((embedding::vector(384)) vector_cosine_ops) WHERE embedding_model = 'dsig-hash-384'""")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS chunks_hnsw_hash_384")
    op.execute("DELETE FROM document_chunks WHERE embedding_model = 'dsig-hash-384'")
    op.execute("DELETE FROM models WHERE name = 'dsig-hash-384'")
    op.execute("DROP FUNCTION IF EXISTS tenant_id_for_slug(text)")
