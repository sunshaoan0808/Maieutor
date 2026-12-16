"""阅读会话表（reading_sessions），SQLite/PG 方言无关。

Revision ID: 20261225_112_reading_sessions
Revises: 20261224_111_agora
"""
from alembic import op
import sqlalchemy as sa

revision = "20261225_112_reading_sessions"
down_revision = "20261224_111_agora"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reading_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("material_id", sa.Integer(), nullable=False, comment="所属资料"),
        sa.Column(
            "mode",
            sa.String(length=16),
            server_default="text",
            nullable=False,
            comment="阅读模式：text（正文）/ pdf（页码）/ epub（章节）",
        ),
        sa.Column("started_at", sa.DateTime(), nullable=False, comment="会话开始（UTC）"),
        sa.Column("ended_at", sa.DateTime(), nullable=False, comment="最近一次心跳（UTC）"),
        sa.Column(
            "duration_seconds",
            sa.Integer(),
            server_default="0",
            nullable=False,
            comment="累计阅读秒数",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_reading_sessions_user_id", "reading_sessions", ["user_id"])
    op.create_index("ix_reading_sessions_material_id", "reading_sessions", ["material_id"])
    op.create_index(
        "ix_reading_sessions_user_started",
        "reading_sessions",
        ["user_id", "started_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_reading_sessions_user_started", table_name="reading_sessions")
    op.drop_index("ix_reading_sessions_material_id", table_name="reading_sessions")
    op.drop_index("ix_reading_sessions_user_id", table_name="reading_sessions")
    op.drop_table("reading_sessions")
