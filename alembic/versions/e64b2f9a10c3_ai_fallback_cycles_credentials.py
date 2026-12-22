"""Secours VLM, cycles globaux et secret OpenRouter chiffré.

Revision ID: e64b2f9a10c3
Revises: d30a7e4c92f1
"""
from alembic import op
import sqlalchemy as sa
revision = "e64b2f9a10c3"
down_revision = "d30a7e4c92f1"
branch_labels = None
depends_on = None

def upgrade():
    op.execute("""INSERT INTO modeles (usage, provider, model_id, api_url)
        SELECT 'vision_regression', provider, model_id, api_url
        FROM modeles WHERE usage='vision'
        ON CONFLICT (usage) DO NOTHING""")
    op.create_table("ai_quota_cycles",
        sa.Column("scope", sa.String(20), primary_key=True),
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("threshold_tokens", sa.BigInteger(), nullable=False),
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reset_period", sa.String(20), nullable=False, server_default="monthly"),
        sa.Column("period_started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tokens_used >= 0"), sa.CheckConstraint("threshold_tokens > 0"))
    op.create_table("ai_user_cycles",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("ai_provider_credentials",
        sa.Column("provider", sa.String(50), primary_key=True),
        sa.Column("encrypted_key", sa.String(4096), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    conn = op.get_bind()
    old_threshold = conn.execute(sa.text("SELECT threshold_tokens FROM llm_quota_settings WHERE id=1")).scalar() or 100000
    for scope in ("global", "expert_v2"):
        for kind in ("chat", "vision"):
            conn.execute(sa.text("""INSERT INTO ai_quota_cycles(scope,kind,threshold_tokens)
              VALUES (:scope,:kind,:threshold) ON CONFLICT DO NOTHING"""),
              {"scope":scope,"kind":kind,"threshold":old_threshold})
    # Existing individual counters remain intact for legacy clients; no fabricated global consumption.

def downgrade():
    op.drop_table("ai_provider_credentials")
    op.drop_table("ai_user_cycles")
    op.drop_table("ai_quota_cycles")
    op.execute("DELETE FROM modeles WHERE usage='vision_regression'")
