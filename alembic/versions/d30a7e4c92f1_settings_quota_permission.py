"""Ajoute une permission indépendante pour le seuil de régression LLM.

Revision ID: d30a7e4c92f1
Revises: 9a71e0c82d36

N'altère aucune permission existante. L'accès est désactivé par défaut
pour les rôles ordinaires ; Expert V2 conserve son accès système total.
"""
from alembic import op
import sqlalchemy as sa

revision = "d30a7e4c92f1"
down_revision = "9a71e0c82d36"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    for role in ("normal", "admin", "expert"):
        conn.execute(sa.text("""
            INSERT INTO access (cle, role, autorise)
            VALUES ('settings:quota', :role, false)
            ON CONFLICT (cle, role) DO NOTHING
        """), {"role": role})


def downgrade():
    op.execute("DELETE FROM access WHERE cle = 'settings:quota'")
