"""新增端侧登录交接一次性码表。

Revision ID: 20261216_101
Revises: 20261215_100
"""
from alembic import op
import sqlalchemy as sa

revision = "20261216_101"
down_revision = "20261215_100"
branch_labels = None
depends_on = None


def _table_names() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "auth_desktop_codes" in _table_names():
        return
    op.create_table(
        "auth_desktop_codes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id", sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("code_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_auth_desktop_codes_user_id", "auth_desktop_codes", ["user_id"]
    )


def downgrade() -> None:
    if "auth_desktop_codes" not in _table_names():
        return
    op.drop_index("ix_auth_desktop_codes_user_id", table_name="auth_desktop_codes")
    op.drop_table("auth_desktop_codes")
