"""结课三件套落库：lesson_wrapups。

一章一用户一份：第一人称错因自传（diary_md）、同伴课后聊聊（group_lines JSONB）、
下回续接点（next_hook）。生成失败时不留半行，重生成走原地更新（id 不变）。

Revision ID: 20261220_105_lesson_wrapup
Revises: 20261219_104_insight_crop
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261220_105_lesson_wrapup"
down_revision = "20261219_104_insight_crop"
branch_labels = None
depends_on = None


def _dialect_defaults() -> tuple:
    """SQLite 不认 '[]'::jsonb 和 now()：同一份 DDL 必须按方言给默认值，
    否则全量 alembic 建库测试会在这一条迁移上直接炸掉。"""
    name = op.get_bind().dialect.name
    if name in ("postgresql", "postgres"):
        return sa.text("'[]'::jsonb"), sa.text("now()")
    return sa.text("'[]'"), sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    json_default, now_default = _dialect_defaults()
    op.create_table(
        "lesson_wrapups",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("material_id", sa.Integer(), nullable=False, comment="所属资料"),
        sa.Column("chapter_id", sa.Integer(), nullable=False, comment="所属章节"),
        sa.Column("diary_md", sa.Text(), server_default="", nullable=False,
                  comment="第一人称错因自传"),
        sa.Column(
            "group_lines",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            server_default=json_default,
            nullable=False,
            comment="同伴群聊 [{speaker,text}]",
        ),
        sa.Column("next_hook", sa.String(length=120), server_default="", nullable=False,
                  comment="下回续接点"),
        sa.Column("model", sa.String(length=120), server_default="", nullable=False,
                  comment="生成所用模型"),
        sa.Column("degraded", sa.Boolean(), server_default=sa.text("false"), nullable=False,
                  comment="续接点未能锚定到本课内容时为 true"),
        sa.Column("created_at", sa.DateTime(), server_default=now_default, nullable=False,
                  comment="创建时间"),
        sa.Column("updated_at", sa.DateTime(), server_default=now_default, nullable=False,
                  comment="更新时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "chapter_id", name="uq_lesson_wrapup_user_chapter"),
    )
    op.create_index("ix_lesson_wrapups_user_id", "lesson_wrapups", ["user_id"])
    op.create_index("ix_lesson_wrapups_material_id", "lesson_wrapups", ["material_id"])
    op.create_index("ix_lesson_wrapups_chapter_id", "lesson_wrapups", ["chapter_id"])


def downgrade() -> None:
    op.drop_index("ix_lesson_wrapups_chapter_id", table_name="lesson_wrapups")
    op.drop_index("ix_lesson_wrapups_material_id", table_name="lesson_wrapups")
    op.drop_index("ix_lesson_wrapups_user_id", table_name="lesson_wrapups")
    op.drop_table("lesson_wrapups")
