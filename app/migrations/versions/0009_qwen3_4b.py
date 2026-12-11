"""Catalogue : le modele de chat principal devient qwen3:4b-q4_K_M.

Revision ID: 0009_qwen3_4b
Revises: 0008_quality_dossiers
Create Date: 2026-12-11

Le registre runtime (models.json) et ce catalogue decrivent le meme modele.
qwen3:1.7b reste l'historique mesure (14/16) et n'est plus le defaut.
"""
from alembic import op

revision = "0009_qwen3_4b"
down_revision = "0008_quality_dossiers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE models
           SET name = 'qwen3:4b-q4_K_M', enabled = true
         WHERE name = 'qwen3:1.7b'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE models
           SET name = 'qwen3:1.7b', enabled = false
         WHERE name = 'qwen3:4b-q4_K_M'
    """)
