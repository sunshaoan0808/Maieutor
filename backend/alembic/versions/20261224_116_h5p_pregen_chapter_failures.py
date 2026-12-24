"""H5P pregen failed-chapter cooldown tracking.

Revision ID: 20261224_116
Revises: 20261222_115
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_116"
down_revision = "20261222_115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "h5p_pregen_chapter_failures",
        sa.Column("chapter_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_failed_at", sa.DateTime(), nullable=False),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["chapters.id"], ondelete="CASCADE",
            name="fk_h5p_pregen_chapter_failures_chapter_id_chapters",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE",
            name="fk_h5p_pregen_chapter_failures_user_id_users",
        ),
        sa.PrimaryKeyConstraint("chapter_id", name="pk_h5p_pregen_chapter_failures"),
    )
    op.create_index(
        "ix_h5p_pregen_chapter_failures_user_id",
        "h5p_pregen_chapter_failures",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_h5p_pregen_chapter_failures_user_id", table_name="h5p_pregen_chapter_failures")
    op.drop_table("h5p_pregen_chapter_failures")
