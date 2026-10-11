"""Per-session logout revocations.

Revision ID: 20261011_40
Revises: 20261011_39
"""
from alembic import op
import sqlalchemy as sa

revision = "20261011_40"
down_revision = "20261011_39"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "revoked_session_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("jti", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_revoked_sessions_expires_at", "revoked_session_tokens", ["expires_at"])


def downgrade():
    op.drop_index("ix_revoked_sessions_expires_at", table_name="revoked_session_tokens")
    op.drop_table("revoked_session_tokens")
