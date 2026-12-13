"""Persist active and pending embedding providers.
Revision ID: c4a83f01d9a2
Revises: b8e41c7f902a
"""
from alembic import op
import sqlalchemy as sa
revision = "c4a83f01d9a2"
down_revision = "b8e41c7f902a"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("rag_index_state", sa.Column("embedding_provider", sa.String(50), nullable=False, server_default="openrouter"))
    op.add_column("rag_reindex_jobs", sa.Column("target_provider", sa.String(50), nullable=False, server_default="openrouter"))

def downgrade():
    op.drop_column("rag_reindex_jobs", "target_provider")
    op.drop_column("rag_index_state", "embedding_provider")
