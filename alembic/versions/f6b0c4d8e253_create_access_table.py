"""creer la table access (matrice d'acces par role)

Revision ID: f6b0c4d8e253
Revises: e5a9b3c7d142
Create Date: 2026-12-10 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f6b0c4d8e253"
down_revision: Union[str, Sequence[str], None] = "e5a9b3c7d142"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLES = ("normal", "admin", "expert")
ALL = ("normal", "admin", "expert")
ADMIN_EXPERT = ("admin", "expert")
EXPERT = ("expert",)

# Valeurs par défaut = celles de la maquette du settings-dialog / app-sidebar.
DEFAULT_ACCESS: dict[str, tuple[str, ...]] = {
    "page:apercu": ALL,
    "page:chatbot": ALL,
    "page:textes": ALL,
    "page:add-texte": ADMIN_EXPERT,
    "page:categories": ADMIN_EXPERT,
    "page:statuts": ADMIN_EXPERT,
    "page:themes": ADMIN_EXPERT,
    "page:users": ADMIN_EXPERT,
    "page:code-douanes": EXPERT,
    "page:historiques": ADMIN_EXPERT,
    "page:consommations": EXPERT,
    "page:bdd-vectorielle": EXPERT,
    "settings:apparence": ALL,
    "settings:documents": ADMIN_EXPERT,
    "settings:prompt": EXPERT,
    "settings:env": EXPERT,
    "settings:acces": EXPERT,
}


def upgrade() -> None:
    access = op.create_table(
        "access",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cle", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("autorise", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("cle", "role", name="uq_access_cle_role"),
    )
    op.create_index("ix_access_id", "access", ["id"])
    op.create_index("ix_access_cle", "access", ["cle"])

    op.bulk_insert(
        access,
        [
            {"cle": cle, "role": role, "autorise": role in allowed}
            for cle, allowed in DEFAULT_ACCESS.items()
            for role in ROLES
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_access_cle", table_name="access")
    op.drop_index("ix_access_id", table_name="access")
    op.drop_table("access")