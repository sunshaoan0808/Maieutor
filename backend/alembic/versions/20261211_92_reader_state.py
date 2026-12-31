"""reader_state: 阅读进度 / 书签 / 批注三张表

Revision ID: 20261211_92
Revises: 20261211_91
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_92"
down_revision = "20261211_91"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "material_reading_progress",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("offset", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("percent", sa.Float(), nullable=False, server_default="0"),
        sa.Column("chapter_title", sa.String(length=200), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.UniqueConstraint(
            "user_id",
            "material_id",
            name="uq_material_reading_progress_user_material",
        ),
    )
    op.create_index(
        "ix_material_reading_progress_user_id",
        "material_reading_progress",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_material_reading_progress_material_id",
        "material_reading_progress",
        ["material_id"],
        unique=False,
    )

    op.create_table(
        "material_bookmarks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("offset", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("percent", sa.Float(), nullable=False, server_default="0"),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
    )
    op.create_index(
        "ix_material_bookmarks_user_id", "material_bookmarks", ["user_id"], unique=False
    )
    op.create_index(
        "ix_material_bookmarks_material_id",
        "material_bookmarks",
        ["material_id"],
        unique=False,
    )

    op.create_table(
        "material_annotations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False, server_default="-1"),
        sa.Column("end_offset", sa.Integer(), nullable=False, server_default="-1"),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("color", sa.String(length=16), nullable=False, server_default="amber"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
    )
    op.create_index(
        "ix_material_annotations_user_id", "material_annotations", ["user_id"], unique=False
    )
    op.create_index(
        "ix_material_annotations_material_id",
        "material_annotations",
        ["material_id"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_material_annotations_material_id", table_name="material_annotations")
    op.drop_index("ix_material_annotations_user_id", table_name="material_annotations")
    op.drop_table("material_annotations")

    op.drop_index("ix_material_bookmarks_material_id", table_name="material_bookmarks")
    op.drop_index("ix_material_bookmarks_user_id", table_name="material_bookmarks")
    op.drop_table("material_bookmarks")

    op.drop_index(
        "ix_material_reading_progress_material_id", table_name="material_reading_progress"
    )
    op.drop_index(
        "ix_material_reading_progress_user_id", table_name="material_reading_progress"
    )
    op.drop_table("material_reading_progress")
