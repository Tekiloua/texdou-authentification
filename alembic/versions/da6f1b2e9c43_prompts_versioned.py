"""Add versioned prompts, preserving existing prompts as runtime fallbacks.
Revision ID: da6f1b2e9c43
Revises: c4a83f01d9a2
"""
from alembic import op
import sqlalchemy as sa
revision = "da6f1b2e9c43"
down_revision = "c4a83f01d9a2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("prompts",
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("active_version", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("prompt_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("prompt_key", sa.String(60), sa.ForeignKey("prompts.key", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.UniqueConstraint("prompt_key", "version", name="uq_prompt_version"))


def downgrade():
    op.drop_table("prompt_versions")
    op.drop_table("prompts")
