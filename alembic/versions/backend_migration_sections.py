"""Sections facultatives des chapitres du Code des douanes.
Revision ID: e62c3a4b9d10
Revises: da6f1b2e9c43
"""
from alembic import op
import sqlalchemy as sa

revision = "e62c3a4b9d10"
down_revision = "da6f1b2e9c43"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("code_douane_sections"):
        op.create_table(
            "code_douane_sections",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("chapitre_id", sa.Integer(), sa.ForeignKey("code_douane_chapitres.id", ondelete="CASCADE"), nullable=False),
            sa.Column("numero", sa.String(), nullable=False),
            sa.Column("titre", sa.String(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index("ix_code_douane_sections_id", "code_douane_sections", ["id"])
        op.create_index("ix_code_douane_sections_chapitre_id", "code_douane_sections", ["chapitre_id"])
    cols = {col["name"] for col in sa.inspect(conn).get_columns("code_douane_articles")}
    if "section_id" not in cols:
        op.add_column("code_douane_articles", sa.Column("section_id", sa.Integer(), nullable=True))
        op.create_foreign_key("fk_code_douane_articles_section_id", "code_douane_articles", "code_douane_sections", ["section_id"], ["id"], ondelete="SET NULL")
        op.create_index("ix_code_douane_articles_section_id", "code_douane_articles", ["section_id"])


def downgrade():
    op.drop_index("ix_code_douane_articles_section_id", table_name="code_douane_articles")
    op.drop_constraint("fk_code_douane_articles_section_id", "code_douane_articles", type_="foreignkey")
    op.drop_column("code_douane_articles", "section_id")
    op.drop_index("ix_code_douane_sections_chapitre_id", table_name="code_douane_sections")
    op.drop_index("ix_code_douane_sections_id", table_name="code_douane_sections")
    op.drop_table("code_douane_sections")
