"""U3 durable, owner-scoped export jobs.

Revision ID: 20261014_52
Revises: 20261014_51
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_52"
down_revision = "20261014_51"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "account_exports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("file_path", sa.String(500)),
        sa.Column("size_bytes", sa.BigInteger()),
        sa.Column("error", sa.String(80)),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime()),
        sa.Column("expires_at", sa.DateTime()),
    )
    op.create_index("ix_account_exports_user_created", "account_exports", ["user_id", "created_at"])
    op.create_index(
        "uq_account_exports_one_active", "account_exports", ["user_id"],
        unique=True, sqlite_where=sa.text("status IN ('pending','running')"),
        postgresql_where=sa.text("status IN ('pending','running')"),
    )


def downgrade():
    op.drop_index("uq_account_exports_one_active", table_name="account_exports")
    op.drop_index("ix_account_exports_user_created", table_name="account_exports")
    op.drop_table("account_exports")
