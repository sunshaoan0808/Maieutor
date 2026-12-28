"""Add question_sources and question_analyses tables for 3-tier progressive question distillation.

Revision ID: 20261227_114
Revises: 20261227_113
Create Date: 2026-12-27 21:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261227_114"
down_revision = "20261227_113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "question_sources" not in tables:
        op.create_table(
            "question_sources",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_kind", sa.String(length=32), nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("chapter_id", sa.Integer(), sa.ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True),
            sa.Column("source_revision", sa.String(length=64), nullable=False),
            sa.Column("locator", sa.String(length=120), nullable=False),
            sa.Column("part_path", sa.String(length=80), nullable=False, server_default=""),
            sa.Column("item_no", sa.String(length=32), nullable=False, server_default=""),
            sa.Column("item_revision", sa.String(length=64), nullable=False),
            sa.Column("parent_ref", sa.String(length=120), nullable=True),
            sa.Column("shared_context", sa.Text(), nullable=True),
            sa.Column("stem", sa.Text(), nullable=False),
            sa.Column("options_json", sa.JSON(), nullable=True),
            sa.Column("official_answer", sa.Text(), nullable=True),
            sa.Column("answer_origin", sa.String(length=24), nullable=False, server_default="none"),
            sa.Column("answer_source_ref", sa.JSON(), nullable=True),
            sa.Column("page_no", sa.Integer(), nullable=True),
            sa.Column("line_no", sa.Integer(), nullable=True),
            sa.Column("page_image_refs", sa.JSON(), nullable=True),
            sa.Column("needs_visual", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("question_id", sa.Integer(), sa.ForeignKey("questions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("usability_level", sa.String(length=24), nullable=False, server_default="practice"),
            sa.Column("dispute_state", sa.String(length=24), nullable=False, server_default="none"),
            sa.Column("dispute_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint(
                "user_id",
                "source_kind",
                "source_id",
                "source_revision",
                "locator",
                "part_path",
                name="uq_question_sources_identity",
            ),
        )
        op.create_index("ix_question_sources_user_id", "question_sources", ["user_id"])
        op.create_index("ix_question_sources_chapter_id", "question_sources", ["chapter_id"])
        op.create_index("ix_question_sources_question_id", "question_sources", ["question_id"])
        op.create_index(
            "ix_question_sources_owner_source_active",
            "question_sources",
            ["user_id", "source_kind", "source_id", "is_active"],
        )
        op.create_index(
            "ix_question_sources_owner_chapter_active",
            "question_sources",
            ["user_id", "chapter_id", "is_active"],
        )
        op.create_index(
            "ix_question_sources_owner_usability",
            "question_sources",
            ["user_id", "usability_level", "is_active"],
        )

    if "question_analyses" not in tables:
        op.create_table(
            "question_analyses",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "question_source_id",
                sa.Integer(),
                sa.ForeignKey("question_sources.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("item_revision", sa.String(length=64), nullable=False),
            sa.Column("tier", sa.String(length=16), nullable=False),
            sa.Column("analyzer_version", sa.String(length=32), nullable=False, server_default="v1"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="ready"),
            sa.Column("usability_level", sa.String(length=24), nullable=False, server_default="practice"),
            sa.Column("capability_tag", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("structural_signature", sa.String(length=320), nullable=False, server_default=""),
            sa.Column("novel_vs_sibling", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("model_name", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint(
                "user_id",
                "question_source_id",
                "item_revision",
                "tier",
                "analyzer_version",
                name="uq_question_analyses_identity",
            ),
        )
        op.create_index("ix_question_analyses_user_id", "question_analyses", ["user_id"])
        op.create_index("ix_question_analyses_question_source_id", "question_analyses", ["question_source_id"])
        op.create_index(
            "ix_question_analyses_owner_tier_status",
            "question_analyses",
            ["user_id", "tier", "status"],
        )
        op.create_index(
            "ix_question_analyses_owner_capability",
            "question_analyses",
            ["user_id", "capability_tag", "status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "question_analyses" in tables:
        op.drop_table("question_analyses")
    if "question_sources" in tables:
        op.drop_table("question_sources")
