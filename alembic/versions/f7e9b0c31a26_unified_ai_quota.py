"""Unifier le seuil de consommation LLM + VLM.

Revision ID: f7e9b0c31a26
Revises: e64b2f9a10c3
"""
from alembic import op
import sqlalchemy as sa
revision = "f7e9b0c31a26"
down_revision = "e64b2f9a10c3"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("ai_unified_cycles",
        sa.Column("scope", sa.String(20), primary_key=True),
        sa.Column("threshold_tokens", sa.BigInteger(), nullable=False),
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reset_period", sa.String(20), nullable=False, server_default="monthly"),
        sa.Column("period_started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tokens_used >= 0"), sa.CheckConstraint("threshold_tokens > 0"))
    conn = op.get_bind()
    # Ancienne comptabilisation : sélectionner la source la plus complète pour LLM
    # (ancien compteur ou cycles LLM) pour éviter un double comptage. Ajouter VLM.
    # Les historiques restent inchangés. Les quotas anciens ne sont pas additionnés
    # une seconde fois quand ils correspondent à une même génération.
    for scope in ("global", "expert_v2"):
        conn.execute(sa.text("""
            WITH legacy AS (
                SELECT COALESCE(SUM(q.tokens_used),0) AS amount
                  FROM llm_user_quotas q JOIN users u ON u.id=q.user_id
                 WHERE (u.role = 'expert_v2') = (:scope = 'expert_v2')
            ),
            per_kind AS (
                SELECT kind, COALESCE(SUM(c.tokens_used),0) AS amount
                  FROM ai_user_cycles c JOIN users u ON u.id=c.user_id
                 WHERE (u.role = 'expert_v2') = (:scope = 'expert_v2')
                 GROUP BY kind
            ),
            old_cycles AS (
                SELECT kind, tokens_used, threshold_tokens, reset_period, period_started_at
                  FROM ai_quota_cycles WHERE scope=:scope
            )
            INSERT INTO ai_unified_cycles
                (scope, threshold_tokens, tokens_used, reset_period, period_started_at)
            SELECT :scope,
                COALESCE((SELECT threshold_tokens FROM old_cycles WHERE kind='chat'),100000),
                GREATEST(
                    COALESCE((SELECT amount FROM legacy),0),
                    COALESCE((SELECT amount FROM per_kind WHERE kind='chat'),0),
                    COALESCE((SELECT tokens_used FROM old_cycles WHERE kind='chat'),0)
                ) + GREATEST(
                    COALESCE((SELECT amount FROM per_kind WHERE kind='vision'),0),
                    COALESCE((SELECT tokens_used FROM old_cycles WHERE kind='vision'),0)
                ),
                COALESCE((SELECT reset_period FROM old_cycles WHERE kind='chat'),'monthly'),
                now()
            ON CONFLICT (scope) DO NOTHING
        """), {"scope":scope})

def downgrade():
    op.drop_table("ai_unified_cycles")
