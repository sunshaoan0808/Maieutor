"""App-wide monthly AI token budget and usage ledger."""
from alembic import op
import sqlalchemy as sa


revision = "20261217_113_ai_budget"
down_revision = "20261225_112_reading_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_budget_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("monthly_token_limit", sa.Integer(), nullable=False, server_default="2000000"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("overage_consent_period", sa.String(length=7), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_ai_budget_settings_user"),
    )
    op.create_index("ix_ai_budget_settings_user_id", "ai_budget_settings", ["user_id"])
    op.create_table(
        "ai_usage_monthly",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_key", sa.String(length=7), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "period_key", name="uq_ai_usage_monthly_user_period"),
    )
    op.create_index("ix_ai_usage_monthly_user_id", "ai_usage_monthly", ["user_id"])
    op.create_index("ix_ai_usage_monthly_period_key", "ai_usage_monthly", ["period_key"])


def downgrade() -> None:
    op.drop_index("ix_ai_usage_monthly_period_key", table_name="ai_usage_monthly")
    op.drop_index("ix_ai_usage_monthly_user_id", table_name="ai_usage_monthly")
    op.drop_table("ai_usage_monthly")
    op.drop_index("ix_ai_budget_settings_user_id", table_name="ai_budget_settings")
    op.drop_table("ai_budget_settings")
