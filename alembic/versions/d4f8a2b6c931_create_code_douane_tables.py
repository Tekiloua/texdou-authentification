"""create code des douanes tables (titres, chapitres, articles)

Revision ID: d4f8a2b6c931
Revises: c91e7a42d603
Create Date: 2026-12-09 10:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d4f8a2b6c931"
down_revision: Union[str, Sequence[str], None] = "c91e7a42d603"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # main.py exécute Base.metadata.create_all() au démarrage : si le serveur
    # a déjà été lancé avec la route /code-douanes avant cette migration, les
    # tables existent déjà. On saute alors leur création au lieu d'échouer.
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table("code_douane_titres"):
        op.create_table(
            "code_douane_titres",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("numero", sa.String(), nullable=False),
            sa.Column("titre", sa.String(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index(
            op.f("ix_code_douane_titres_id"), "code_douane_titres", ["id"], unique=False
        )

    if not inspector.has_table("code_douane_chapitres"):
        op.create_table(
            "code_douane_chapitres",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "titre_id",
                sa.Integer(),
                sa.ForeignKey("code_douane_titres.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("numero", sa.String(), nullable=False),
            sa.Column("titre", sa.String(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index(
            op.f("ix_code_douane_chapitres_id"), "code_douane_chapitres", ["id"], unique=False
        )
        op.create_index(
            op.f("ix_code_douane_chapitres_titre_id"),
            "code_douane_chapitres",
            ["titre_id"],
            unique=False,
        )

    if not inspector.has_table("code_douane_articles"):
        op.create_table(
            "code_douane_articles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "chapitre_id",
                sa.Integer(),
                sa.ForeignKey("code_douane_chapitres.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("numero", sa.String(), nullable=False),
            sa.Column("titre", sa.String(), nullable=False),
            sa.Column("contenu", sa.Text(), nullable=False),
            # Suivi de l'indexation Chroma (hash du texte embeddé + date)
            sa.Column("index_hash", sa.String(), nullable=True),
            sa.Column("indexed_at", sa.DateTime(), nullable=True),
        )
        op.create_index(
            op.f("ix_code_douane_articles_id"), "code_douane_articles", ["id"], unique=False
        )
        op.create_index(
            op.f("ix_code_douane_articles_chapitre_id"),
            "code_douane_articles",
            ["chapitre_id"],
            unique=False,
        )


def downgrade() -> None:
    # Ordre inverse des dépendances (articles -> chapitres -> titres).
    # NB : supprime aussi les données du Code des douanes ; les vecteurs
    # Chroma "article:{id}" ne sont PAS supprimés par cette migration.
    op.drop_index(op.f("ix_code_douane_articles_chapitre_id"), table_name="code_douane_articles")
    op.drop_index(op.f("ix_code_douane_articles_id"), table_name="code_douane_articles")
    op.drop_table("code_douane_articles")

    op.drop_index(op.f("ix_code_douane_chapitres_titre_id"), table_name="code_douane_chapitres")
    op.drop_index(op.f("ix_code_douane_chapitres_id"), table_name="code_douane_chapitres")
    op.drop_table("code_douane_chapitres")

    op.drop_index(op.f("ix_code_douane_titres_id"), table_name="code_douane_titres")
    op.drop_table("code_douane_titres")