"""教练轮次记录（lesson_tutor_turns），SQLite/PG 方言无关。

Revision ID: 20261223_108_lesson_tutor
Revises: 20261222_107_lesson_discussion
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261223_108_lesson_tutor"
down_revision = "20261222_107_lesson_discussion"
branch_labels = None
depends_on = None

def _dialect_defaults() -> tuple:
    name = op.get_bind().dialect.name
    if name in ("postgresql", "postgres"):
        return sa.text("now()")
    return sa.text("CURRENT_TIMESTAMP")

def upgrade() -> None:
    now_default = _dialect_defaults()
    op.create_table(
        "lesson_tutor_turns",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("material_id", sa.Integer(), nullable=False, comment="所属资料"),
        sa.Column("chapter_id", sa.Integer(), nullable=False, comment="所属章节"),
        sa.Column("role", sa.String(length=16), nullable=False, comment="assistant / user"),
        sa.Column("kind", sa.String(length=16), nullable=False, comment="explain / question / answer / feedback / hint"),
        sa.Column("content", sa.Text(), nullable=False, comment="正文/问题/回答"),
        sa.Column("verdict", sa.String(length=16), nullable=True, comment="仅 feedback: pass / partial / fail"),
        sa.Column("step", sa.Integer(), server_default="1", nullable=False, comment="对应本章第 N 个 key_point，1..3"),
        sa.Column("tokens_used", sa.Integer(), server_default="0", nullable=False, comment="本次调用 tokens"),
        sa.Column("model", sa.String(length=120), server_default="", nullable=False, comment="实际模型"),
        sa.Column("created_at", sa.DateTime(), server_default=now_default, nullable=False, comment="创建时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_lesson_tutor_turns_user_chapter",
        "lesson_tutor_turns",
        ["user_id", "chapter_id"],
    )
    op.create_index(
        "ix_lesson_tutor_turns_user_created",
        "lesson_tutor_turns",
        ["user_id", "created_at"],
    )

def downgrade() -> None:
    op.drop_index(
        "ix_lesson_tutor_turns_user_created", table_name="lesson_tutor_turns"
    )
    op.drop_index(
        "ix_lesson_tutor_turns_user_chapter", table_name="lesson_tutor_turns"
    )
    op.drop_table("lesson_tutor_turns")
