"""学习者档案（learner_profiles），SQLite/PG 方言无关。

Revision ID: 20261224_109_learner_profiles
Revises: 20261223_108_lesson_tutor
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_109_learner_profiles"
down_revision = "20261223_108_lesson_tutor"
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
        "learner_profiles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("name", sa.String(length=30), server_default="", nullable=False,
                  comment="档案昵称"),
        sa.Column("gender", sa.String(length=16), server_default="unspecified", nullable=False,
                  comment="性别"),
        sa.Column("teaching_language", sa.String(length=12), server_default="zh-CN",
                  nullable=False, comment="教学语言"),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False,
                  comment="是否当前档案"),
        sa.Column("created_at", sa.DateTime(), server_default=now_default, nullable=False,
                  comment="创建时间"),
        sa.CheckConstraint(
            "gender IN ('female','male','other','unspecified')",
            name="ck_learner_profile_gender",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_learner_profiles_user_id", "learner_profiles", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_learner_profiles_user_id", table_name="learner_profiles")
    op.drop_table("learner_profiles")
