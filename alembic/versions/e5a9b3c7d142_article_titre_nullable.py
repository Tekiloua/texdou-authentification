"""rendre code_douane_articles.titre facultatif

Revision ID: e5a9b3c7d142
Revises: d4f8a2b6c931
Create Date: 2026-12-09 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e5a9b3c7d142"
down_revision: Union[str, Sequence[str], None] = "d4f8a2b6c931"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Les données existantes sont conservées telles quelles.
    op.alter_column(
        "code_douane_articles",
        "titre",
        existing_type=sa.String(),
        nullable=True,
    )


def downgrade() -> None:
    # Les articles sans titre ont NULL : on met une chaîne vide avant de
    # remettre NOT NULL, sinon le downgrade échoue.
    op.execute("UPDATE code_douane_articles SET titre = '' WHERE titre IS NULL")
    op.alter_column(
        "code_douane_articles",
        "titre",
        existing_type=sa.String(),
        nullable=False,
    )