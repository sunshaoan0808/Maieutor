"""世界（worlds）与三位同伴（world_companions），SQLite/PG 方言无关。

Revision ID: 20261221_106_worlds
Revises: 20261220_105_lesson_wrapup
"""
from alembic import op
import sqlalchemy as sa

revision = "20261221_106_worlds"
down_revision = "20261220_105_lesson_wrapup"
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
        "worlds",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("name", sa.String(length=50), server_default="", nullable=False,
                  comment="世界名称"),
        sa.Column("story", sa.Text(), server_default="", nullable=False,
                  comment="世界背景"),
        sa.Column("learner_profile", sa.Text(), server_default="", nullable=False,
                  comment="学习者画像"),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False,
                  comment="是否当前激活世界"),
        sa.Column("created_at", sa.DateTime(), server_default=now_default, nullable=False,
                  comment="创建时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_worlds_user_id", "worlds", ["user_id"])

    op.create_table(
        "world_companions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("world_id", sa.Integer(), nullable=False, comment="所属世界"),
        sa.Column("slot", sa.String(length=8), nullable=False, comment="槽位 npc_a/npc_b/npc_c"),
        sa.Column("name", sa.String(length=50), server_default="", nullable=False,
                  comment="同伴名字"),
        sa.Column("bio", sa.String(length=200), server_default="", nullable=False,
                  comment="同伴简介"),
        sa.Column("pronoun", sa.String(length=20), server_default="", nullable=False,
                  comment="称呼/代词"),
        sa.Column("personality", sa.Text(), server_default="", nullable=False,
                  comment="性格设定"),
        sa.CheckConstraint("slot IN ('npc_a', 'npc_b', 'npc_c')", name="ck_world_companion_slot"),
        sa.ForeignKeyConstraint(["world_id"], ["worlds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("world_id", "slot", name="uq_world_companion_world_slot"),
    )
    op.create_index("ix_world_companions_world_id", "world_companions", ["world_id"])


def downgrade() -> None:
    op.drop_index("ix_world_companions_world_id", table_name="world_companions")
    op.drop_table("world_companions")
    op.drop_index("ix_worlds_user_id", table_name="worlds")
    op.drop_table("worlds")
