"""Réinitialise les permissions ordinaires et ajoute les actions utilisateurs.

Revision ID: 9a71e0c82d36
Revises: 7c91a2e5f4b0
"""
from alembic import op
import sqlalchemy as sa

revision = "9a71e0c82d36"
down_revision = "7c91a2e5f4b0"
branch_labels = None
depends_on = None

ACTIONS = ("action:users-create", "action:users-update", "action:users-delete")
ROLES = ("normal", "admin", "expert")

def upgrade():
    connection = op.get_bind()
    # Sauvegarde PostgreSQL indispensable : cette révocation est volontaire.
    connection.execute(sa.text("UPDATE access SET autorise = false"))
    for key in ACTIONS:
        for role in ROLES:
            connection.execute(sa.text(
                "INSERT INTO access (cle, role, autorise) VALUES (:cle, :role, false) "
                "ON CONFLICT (cle, role) DO UPDATE SET autorise = false"
            ), {"cle": key, "role": role})

def downgrade():
    # Les anciennes décisions n'ont pas été conservées dans la migration.
    # Ne pas rétablir artificiellement des autorisations historiques.
    raise RuntimeError("Réinitialisation des permissions non réversible : restaurer une sauvegarde")
