"""Modèle de régression, seuil global et compteur individuel réinitialisable.
Revision ID: 2a6f9c8e4b10
Revises: da6f1b2e9c43
"""
from alembic import op
import sqlalchemy as sa
revision = "2a6f9c8e4b10"
down_revision = "e62c3a4b9d10"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""INSERT INTO modeles (usage, provider, model_id, api_url)
        SELECT 'regression', provider, model_id, api_url FROM modeles WHERE usage = 'chat'
        ON CONFLICT (usage) DO NOTHING""")
    op.create_table("llm_quota_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("threshold_tokens", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.CheckConstraint("threshold_tokens > 0", name="ck_llm_quota_positive"))
    op.execute("INSERT INTO llm_quota_settings (id, threshold_tokens) VALUES (1, 100000)")
    op.create_table("llm_user_quotas",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tokens_used >= 0", name="ck_llm_tokens_nonnegative"))


def downgrade():
    op.drop_table("llm_user_quotas")
    op.drop_table("llm_quota_settings")
    op.execute("DELETE FROM modeles WHERE usage = 'regression'")
