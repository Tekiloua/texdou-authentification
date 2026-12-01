"""add multiple signataires

Revision ID: c91e7a42d603
Revises: b75ecc1a4af8
"""

from alembic import op
import sqlalchemy as sa


# Revision identifiers
revision = "c91e7a42d603"
down_revision = "b75ecc1a4af8"
branch_labels = None
depends_on = None


def upgrade() -> None:

    # Verrouiller la table pendant la migration
    op.execute(
        "LOCK TABLE textes IN ACCESS EXCLUSIVE MODE"
    )

    # 1. Creer la nouvelle table signataires
    op.create_table(
        "signataires",

        sa.Column(
            "id",
            sa.Integer(),
            primary_key=True
        ),

        sa.Column(
            "texte_id",
            sa.Integer(),
            sa.ForeignKey(
                "textes.id",
                ondelete="CASCADE"
            ),
            nullable=False
        ),

        sa.Column(
            "nom",
            sa.String(),
            nullable=True
        ),

        sa.Column(
            "titre",
            sa.String(),
            nullable=True
        ),

        sa.Column(
            "ordre",
            sa.Integer(),
            nullable=False
        ),
    )

    # 2. Creer un index sur texte_id
    op.create_index(
        "ix_signataires_texte_id",
        "signataires",
        ["texte_id"],
        unique=False
    )

    # 3. Migrer les anciens signataires
    op.execute("""
        INSERT INTO signataires (
            texte_id,
            nom,
            titre,
            ordre
        )
        SELECT
            id,

            CASE
                WHEN lower(btrim(signataire_nom)) = 'vide'
                THEN NULL
                ELSE NULLIF(btrim(signataire_nom), '')
            END,

            CASE
                WHEN lower(btrim(signataire_titre)) = 'vide'
                THEN NULL
                ELSE NULLIF(btrim(signataire_titre), '')
            END,

            0

        FROM textes

        WHERE
            lower(
                btrim(coalesce(signataire_nom, ''))
            ) NOT IN ('', 'vide')

            OR

            lower(
                btrim(coalesce(signataire_titre, ''))
            ) NOT IN ('', 'vide')
    """)

    # 4. Verifier que les donnees ont ete transferees
    op.execute("""
        DO $$
        BEGIN

            IF EXISTS (
                SELECT 1
                FROM textes t

                WHERE (
                    lower(
                        btrim(coalesce(t.signataire_nom, ''))
                    ) NOT IN ('', 'vide')

                    OR

                    lower(
                        btrim(coalesce(t.signataire_titre, ''))
                    ) NOT IN ('', 'vide')
                )

                AND NOT EXISTS (
                    SELECT 1
                    FROM signataires s
                    WHERE s.texte_id = t.id
                )
            )

            THEN
                RAISE EXCEPTION
                    'Migration des signataires incomplete';
            END IF;

        END $$;
    """)

    # 5. Supprimer les anciennes colonnes
    op.drop_column(
        "textes",
        "signataire_nom"
    )

    op.drop_column(
        "textes",
        "signataire_titre"
    )


def downgrade() -> None:

    # Verrouiller les tables
    op.execute("""
        LOCK TABLE textes, signataires
        IN ACCESS EXCLUSIVE MODE
    """)

    # 1. Empecher une perte de donnees
    op.execute("""
        DO $$
        BEGIN

            IF EXISTS (
                SELECT texte_id
                FROM signataires
                GROUP BY texte_id
                HAVING count(*) > 1
            )

            THEN
                RAISE EXCEPTION
                    'Downgrade impossible sans perte : '
                    'plusieurs signataires par texte';
            END IF;

        END $$;
    """)

    # 2. Restaurer les anciennes colonnes
    op.add_column(
        "textes",
        sa.Column(
            "signataire_nom",
            sa.String(),
            nullable=True
        )
    )

    op.add_column(
        "textes",
        sa.Column(
            "signataire_titre",
            sa.String(),
            nullable=True
        )
    )

    # 3. Restaurer les donnees
    op.execute("""
        UPDATE textes t

        SET
            signataire_nom = s.nom,
            signataire_titre = s.titre

        FROM signataires s

        WHERE s.texte_id = t.id
    """)

    # 4. Restaurer les anciens index
    op.create_index(
        "ix_textes_signataire_nom",
        "textes",
        ["signataire_nom"],
        unique=False
    )

    op.create_index(
        "ix_textes_signataire_titre",
        "textes",
        ["signataire_titre"],
        unique=False
    )

    # 5. Supprimer la nouvelle table
    op.drop_index(
        "ix_signataires_texte_id",
        table_name="signataires"
    )

    op.drop_table("signataires")