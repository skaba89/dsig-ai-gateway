"""V24 : recherche hybride (plein texte français + vecteurs).

Revision ID: 0006_rag_hybrid
Revises: 0005_audit_trail
Create Date: 2026-12-09

Colonne ``tsv`` générée par PostgreSQL (configuration ``french`` : racinisation,
mots vides), index GIN. Aucune donnée existante n'est modifiée : la colonne est
calculée pour les fragments déjà présents lors de l'ajout.
"""
from __future__ import annotations

from alembic import op

revision = "0006_rag_hybrid"
down_revision = "0005_audit_trail"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE document_chunks ADD COLUMN tsv tsvector "
               "GENERATED ALWAYS AS (to_tsvector('french', content)) STORED")
    op.execute("CREATE INDEX chunks_tsv ON document_chunks USING gin (tsv)")
    # La politique RLS existante borne la suppression au tenant courant.
    op.execute("GRANT DELETE ON documents TO dsig_app")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON documents FROM dsig_app")
    op.execute("DROP INDEX IF EXISTS chunks_tsv")
    op.execute("ALTER TABLE document_chunks DROP COLUMN IF EXISTS tsv")
