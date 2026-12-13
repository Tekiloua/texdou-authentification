"""Configuration modèles IA, collection active et travaux de réindexation.

Revision ID: a7c2d9e04f11
Revises: f6b0c4d8e253
"""
from alembic import op
import sqlalchemy as sa

revision = "a7c2d9e04f11"
down_revision = "f6b0c4d8e253"
branch_labels = None
depends_on = None

DEFAULTS = {
    "chat": "deepseek/deepseek-v4-flash",
    "embedding": "perplexity/pplx-embed-v1-4b",
    "chunking": "google/gemini-3.1-flash-lite",
    "vision": "google/gemini-3.1-flash-lite",
}


def upgrade():
    modeles = op.create_table(
        "modeles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("usage", sa.String(30), nullable=False, unique=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("model_id", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by", sa.Integer(), nullable=True),
    )
    op.create_index("ix_modeles_usage", "modeles", ["usage"], unique=True)
    op.bulk_insert(modeles, [{"usage": key, "provider": "openrouter", "model_id": value} for key, value in DEFAULTS.items()])
    index_state = op.create_table(
        "rag_index_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("collection_name", sa.String(100), nullable=False),
        sa.Column("embedding_model", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    # Collection legacy 'documents' indexée avec le modèle précédent.
    op.bulk_insert(index_state, [{"id": 1, "collection_name": "documents", "embedding_model": DEFAULTS["embedding"]}])
    op.create_table(
        "rag_reindex_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_collection", sa.String(100), nullable=False),
        sa.Column("target_collection", sa.String(100), nullable=False),
        sa.Column("target_model", sa.String(255), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(1000), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    access = sa.table("access", sa.column("cle", sa.String), sa.column("role", sa.String), sa.column("autorise", sa.Boolean))
    op.bulk_insert(access, [
        {"cle": permission, "role": role, "autorise": role == "expert"}
        for permission in ("modeles:read", "modeles:update", "rag:reindex")
        for role in ("normal", "admin", "expert")
    ])


def downgrade():
    op.execute("DELETE FROM access WHERE cle IN ('modeles:read','modeles:update','rag:reindex')")
    op.drop_table("rag_reindex_jobs")
    op.drop_table("rag_index_state")
    op.drop_index("ix_modeles_usage", table_name="modeles")
    op.drop_table("modeles")
