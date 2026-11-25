"""Track background AI failures and retry budgets.

Revision ID: 20261124_81
Revises: 20261122_80
"""
from alembic import op
import sqlalchemy as sa

revision = "20261124_81"
down_revision = "20261122_80"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ai_issues",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("operation", sa.String(50), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("blocks_owner", sa.Boolean(), nullable=False),
        sa.Column("code", sa.String(80)),
        sa.Column("message", sa.String(400)),
        sa.Column("action", sa.String(400)),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("upstream_status", sa.Integer()),
        sa.Column("upstream_code", sa.String(80)),
        sa.Column("provider_name", sa.String(50)),
        sa.Column("next_retry_at", sa.DateTime()),
        sa.Column("lease_expires_at", sa.DateTime()),
        sa.Column("dismissed_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "operation", "conversation_id", name="uq_ai_issues_owner_job"),
        sa.CheckConstraint("attempts >= 0 AND attempts <= max_attempts AND max_attempts BETWEEN 1 AND 10",
                           name="ck_ai_issues_attempts"),
        sa.CheckConstraint("status IN ('running', 'retrying', 'paused', 'resolved')", name="ck_ai_issues_status"),
    )
    op.create_index("ix_ai_issues_owner_status", "ai_issues", ["user_id", "operation", "status"])
    op.create_index("ix_ai_issues_expiry", "ai_issues", ["operation", "status", "lease_expires_at"])
    op.create_index("ix_ai_issues_conversation_id", "ai_issues", ["conversation_id"])


def downgrade():
    op.drop_table("ai_issues")
