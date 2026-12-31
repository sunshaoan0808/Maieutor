"""讨论课轮次记录（lesson_discussion_turns），SQLite/PG 方言无关。

Revision ID: 20261222_107_lesson_discussion
Revises: 20261221_106_worlds
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261222_107_lesson_discussion"
down_revision = "20261221_106_worlds"
branch_labels = None
depends_on = None


def _dialect_defaults() -> tuple:
    name = op.get_bind().dialect.name
    if name in ("postgresql", "postgres"):
        return sa.text("now()")
    return sa.text("CURRENT_TIMESTAMP")


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    now_default = _dialect_defaults()
    op.create_table(
        "lesson_discussion_turns",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("material_id", sa.Integer(), nullable=False, comment="所属资料"),
        sa.Column("chapter_id", sa.Integer(), nullable=False, comment="所属章节"),
        sa.Column("question", sa.Text(), server_default="", nullable=False,
                  comment="学生提问"),
        sa.Column("lines", _json_type(), nullable=False, comment="同伴回复行"),
        sa.Column("citations", _json_type(), nullable=False, comment="参考出处"),
        sa.Column("tokens_used", sa.Integer(), server_default="0", nullable=False,
                  comment="本轮算力 tokens"),
        sa.Column("model", sa.String(length=120), server_default="", nullable=False,
                  comment="实际模型"),
        sa.Column("created_at", sa.DateTime(), server_default=now_default, nullable=False,
                  comment="创建时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_lesson_discussion_turns_user_chapter",
        "lesson_discussion_turns",
        ["user_id", "chapter_id"],
    )
    op.create_index(
        "ix_lesson_discussion_turns_user_created",
        "lesson_discussion_turns",
        ["user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_lesson_discussion_turns_user_created", table_name="lesson_discussion_turns"
    )
    op.drop_index(
        "ix_lesson_discussion_turns_user_chapter", table_name="lesson_discussion_turns"
    )
    op.drop_table("lesson_discussion_turns")
