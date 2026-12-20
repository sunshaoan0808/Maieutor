"""Add material_distillations table for silent chapter, book, and exam distillation.

Revision ID: 20261220_110
Revises: 20261220_121
Create Date: 2026-12-20 12:40:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261220_110"
down_revision = "20261220_121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "material_distillations" not in set(inspector.get_table_names()):
        op.create_table(
            "material_distillations",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("material_id", sa.Integer(), sa.ForeignKey("materials.id", ondelete="CASCADE"), nullable=False),
            sa.Column("chapter_id", sa.Integer(), sa.ForeignKey("chapters.id", ondelete="CASCADE"), nullable=True),
            sa.Column("scope", sa.String(length=20), nullable=False),
            sa.Column("scope_key", sa.String(length=64), nullable=False),
            sa.Column("source_hash", sa.String(length=64), nullable=False),
            sa.Column("extractor_version", sa.String(length=32), nullable=False, server_default="v1"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="auto_verified"),
            sa.Column("summary_index", sa.Text(), nullable=False, server_default=""),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("previous_payload_json", sa.JSON(), nullable=True),
            sa.Column("model_name", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint(
                "user_id",
                "material_id",
                "scope_key",
                "source_hash",
                "extractor_version",
                name="uq_material_distillations_identity",
            ),
        )
        op.create_index("ix_material_distillations_user_id", "material_distillations", ["user_id"])
        op.create_index("ix_material_distillations_material_id", "material_distillations", ["material_id"])
        op.create_index("ix_material_distillations_chapter_id", "material_distillations", ["chapter_id"])
        op.create_index(
            "ix_material_distillations_lookup",
            "material_distillations",
            ["user_id", "material_id", "scope", "status"],
        )
        op.create_index(
            "ix_material_distillations_chapter_lookup",
            "material_distillations",
            ["user_id", "chapter_id", "status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "material_distillations" in set(inspector.get_table_names()):
        op.drop_table("material_distillations")
