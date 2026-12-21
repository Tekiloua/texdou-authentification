"""Ajoute Expert V2, protège son unicité et promeut un expert existant.

Prérequis : définir TEXDOU_EXPERT_V2_NUMERO dans l'environnement du
processus Alembic avant `alembic upgrade head`.

Revision ID: 7c91a2e5f4b0
Revises: 2a6f9c8e4b10
"""
import os
import sqlalchemy as sa
from alembic import op

revision = "7c91a2e5f4b0"
down_revision = "2a6f9c8e4b10"
branch_labels = None
depends_on = None


def upgrade():
    numero = os.getenv("TEXDOU_EXPERT_V2_NUMERO", "").strip()
    if not (len(numero) == 6 and numero.isdigit()):
        raise RuntimeError("Définir TEXDOU_EXPERT_V2_NUMERO (matricule expert à 6 chiffres) avant migration")

    connection = op.get_bind()
    # Vérifier avant tout changement d'ENUM : ne pas promouvoir au hasard.
    existing = connection.execute(sa.text("SELECT role::text FROM users WHERE numero = :numero"), {"numero": numero}).scalar_one_or_none()
    if existing != "expert":
        raise RuntimeError("Le matricule cible doit correspondre à un utilisateur de rôle expert")
    count = connection.execute(sa.text("SELECT count(*) FROM users WHERE role::text = 'expert_v2'")).scalar_one()
    if count:
        raise RuntimeError("Un compte Expert V2 existe déjà")

    # PostgreSQL ne permet pas d'utiliser une nouvelle valeur ENUM dans la même transaction.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'expert_v2'")

    op.add_column("users", sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.execute(sa.text("UPDATE users SET role = 'expert_v2' WHERE numero = :numero AND role = 'expert' ").bindparams(numero=numero))
    op.create_index("uq_users_single_expert_v2", "users", ["role"], unique=True, postgresql_where=sa.text("role = 'expert_v2'"))


def downgrade():
    # Le type ENUM conserve la valeur supplémentaire. PostgreSQL ne permet pas de la
    # retirer simplement sans reconstruire le type (risque pour les données existantes).
    op.execute("UPDATE users SET role = 'expert' WHERE role = 'expert_v2'")
    op.drop_index("uq_users_single_expert_v2", table_name="users")
    op.drop_column("users", "is_active")
