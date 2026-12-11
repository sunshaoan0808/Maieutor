"""material_highlights: persistent reader highlights

Revision ID: 20261211_90
Revises: 20261211_89
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_90"
down_revision = "20261211_89"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "material_highlights",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False, server_default="-1"),
        sa.Column("end_offset", sa.Integer(), nullable=False, server_default="-1"),
        sa.Column("color", sa.String(length=16), nullable=False, server_default="amber"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"]),
        sa.UniqueConstraint(
            "user_id",
            "material_id",
            "start_offset",
            "end_offset",
            name="uq_material_highlights_user_material_offsets",
        ),
    )
    op.create_index(
        "ix_material_highlights_user_id", "material_highlights", ["user_id"], unique=False
    )
    op.create_index(
        "ix_material_highlights_material_id", "material_highlights", ["material_id"], unique=False
    )


def downgrade():
    op.drop_index("ix_material_highlights_material_id", table_name="material_highlights")
    op.drop_index("ix_material_highlights_user_id", table_name="material_highlights")
    op.drop_table("material_highlights")
