"""Separate active chapter practice from interval reviews.

Revision ID: 20261015_58
Revises: 20261015_57
"""
from alembic import op
import sqlalchemy as sa

revision = "20261015_58"
down_revision = "20261015_57"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chapter_quiz_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_id", sa.Integer(), sa.ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("study_session_id", sa.Integer(), sa.ForeignKey("study_sessions.id", ondelete="SET NULL")),
        sa.Column("attempt_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("questions_json", sa.JSON(), nullable=False),
        sa.Column("answers_json", sa.JSON(), nullable=False),
        sa.Column("grade_json", sa.JSON()),
        sa.Column("source_json", sa.JSON(), nullable=False),
        sa.Column("wrong_question_ids_json", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float()),
        sa.Column("error_code", sa.String(40)),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("submitted_at", sa.DateTime()),
        sa.UniqueConstraint("user_id", "attempt_id", name="uq_chapter_quiz_user_attempt"),
    )
    op.create_index("ix_chapter_quiz_attempts_user_id", "chapter_quiz_attempts", ["user_id"])
    op.create_index("ix_chapter_quiz_attempts_chapter_id", "chapter_quiz_attempts", ["chapter_id"])


def downgrade():
    op.drop_table("chapter_quiz_attempts")
