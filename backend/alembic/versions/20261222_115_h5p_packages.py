"""H5P interactive packages.

Revision ID: 20261222_115
Revises: 20261226_114
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_115"
down_revision = "20261226_114"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "h5p_packages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=True),
        sa.Column("chapter_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("main_library", sa.String(length=120), nullable=False),
        sa.Column("h5p_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("content_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("source", sa.String(length=20), nullable=False, server_default="ai"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["chapters.id"], ondelete="CASCADE", name="fk_h5p_packages_chapter_id_chapters"
        ),
        sa.ForeignKeyConstraint(
            ["material_id"], ["materials.id"], ondelete="SET NULL", name="fk_h5p_packages_material_id_materials"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_h5p_packages_user_id_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_h5p_packages"),
    )
    op.create_index("ix_h5p_packages_user_id", "h5p_packages", ["user_id"], unique=False)
    op.create_index("ix_h5p_packages_chapter_id", "h5p_packages", ["chapter_id"], unique=False)

def downgrade() -> None:
    op.drop_index("ix_h5p_packages_chapter_id", table_name="h5p_packages")
    op.drop_index("ix_h5p_packages_user_id", table_name="h5p_packages")
    op.drop_table("h5p_packages")
