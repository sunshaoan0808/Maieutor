"""新增 AI 写权限三级配置、待确认动作与执行审计表。

Revision ID: 20261217_102
Revises: 20261216_101
"""
from alembic import op
import sqlalchemy as sa

revision = "20261217_102"
down_revision = "20261216_101"
branch_labels = None
depends_on = None


def _table_names() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _table_names()

    if "ai_permission_settings" not in existing:
        op.create_table(
            "ai_permission_settings",
            sa.Column(
                "user_id", sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                primary_key=True, nullable=False,
            ),
            sa.Column(
                "mode", sa.String(length=20), nullable=False,
                server_default="readonly",
            ),
            sa.Column(
                "updated_at", sa.DateTime(), nullable=False,
                server_default=sa.func.now(),
            ),
        )

    if "ai_pending_actions" not in existing:
        op.create_table(
            "ai_pending_actions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "user_id", sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("tool", sa.String(length=120), nullable=False),
            sa.Column("args_json", sa.Text(), nullable=False),
            sa.Column("summary", sa.String(length=300), nullable=False),
            sa.Column(
                "status", sa.String(length=20), nullable=False,
                server_default="pending",
            ),
            sa.Column(
                "created_at", sa.DateTime(), nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("context_json", sa.Text(), nullable=True),
        )
        op.create_index(
            "ix_ai_pending_actions_user_id", "ai_pending_actions", ["user_id"]
        )

    if "ai_action_log" not in existing:
        op.create_table(
            "ai_action_log",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "user_id", sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("tool", sa.String(length=120), nullable=False),
            sa.Column("args_digest", sa.String(length=64), nullable=False),
            sa.Column("before_json", sa.Text(), nullable=True),
            sa.Column("after_json", sa.Text(), nullable=True),
            sa.Column(
                "approved", sa.Boolean(), nullable=False, server_default="1",
            ),
            sa.Column(
                "created_at", sa.DateTime(), nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_ai_action_log_user_id", "ai_action_log", ["user_id"]
        )

    if "ai_permission_settings" in _table_names() and "users" in _table_names():
        # 存量用户保持上线前的行为（AI 写工具直接执行），新用户走服务层默认 readonly。
        # 否则迁移一上线，所有人「练习结果」等直写工具会被静默拦住。
        op.execute(
            sa.text(
                """
                INSERT INTO ai_permission_settings (user_id, mode, updated_at)
                SELECT u.id, 'manage', CURRENT_TIMESTAMP
                FROM users AS u
                WHERE NOT EXISTS (
                    SELECT 1 FROM ai_permission_settings AS s WHERE s.user_id = u.id
                )
                """
            )
        )


def downgrade() -> None:
    existing = _table_names()
    if "ai_action_log" in existing:
        op.drop_index("ix_ai_action_log_user_id", table_name="ai_action_log")
        op.drop_table("ai_action_log")
    if "ai_pending_actions" in existing:
        op.drop_index(
            "ix_ai_pending_actions_user_id", table_name="ai_pending_actions"
        )
        op.drop_table("ai_pending_actions")
    if "ai_permission_settings" in existing:
        op.drop_table("ai_permission_settings")
