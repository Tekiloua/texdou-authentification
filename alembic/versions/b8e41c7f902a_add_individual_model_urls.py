"""URLs individuelles pour chaque usage IA et snapshot de la collection active.
Revision ID: b8e41c7f902a
Revises: a7c2d9e04f11
"""
from alembic import op
import sqlalchemy as sa
import os

revision = "b8e41c7f902a"
down_revision = "a7c2d9e04f11"
branch_labels = None
depends_on = None

CHAT = os.getenv("OPENROUTER_CHAT_URL", "https://openrouter.ai/api/v1/chat/completions")
EMBED = os.getenv("OPENROUTER_EMBEDDINGS_URL", "https://openrouter.ai/api/v1/embeddings")


def upgrade():
    op.add_column("modeles", sa.Column("api_url", sa.String(2048), nullable=True))
    op.execute(sa.text("UPDATE modeles SET api_url = :chat WHERE usage IN ('chat','chunking','vision')").bindparams(chat=CHAT))
    op.execute(sa.text("UPDATE modeles SET api_url = :embed WHERE usage = 'embedding'").bindparams(embed=EMBED))
    with op.batch_alter_table("modeles") as batch:
        batch.alter_column("api_url", nullable=False)
    op.add_column("rag_index_state", sa.Column("embedding_url", sa.String(2048), nullable=True))
    op.execute(sa.text("UPDATE rag_index_state SET embedding_url = :url").bindparams(url=EMBED))
    with op.batch_alter_table("rag_index_state") as batch:
        batch.alter_column("embedding_url", nullable=False)
    op.add_column("rag_reindex_jobs", sa.Column("target_url", sa.String(2048), nullable=True))
    op.execute(sa.text("UPDATE rag_reindex_jobs SET target_url = :url").bindparams(url=EMBED))
    with op.batch_alter_table("rag_reindex_jobs") as batch:
        batch.alter_column("target_url", nullable=False)


def downgrade():
    op.drop_column("rag_reindex_jobs", "target_url")
    op.drop_column("rag_index_state", "embedding_url")
    op.drop_column("modeles", "api_url")
