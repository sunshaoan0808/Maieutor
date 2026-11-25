"""Daily completion display claims and independent evening review reminders."""
from alembic import op
import sqlalchemy as sa

revision = "20261015_59"
down_revision = "20261015_58"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "day_completion_acks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("local_day", sa.Date(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "local_day", name="uq_day_completion_ack_user_day"),
    )
    op.create_index("ix_day_completion_acks_user_id", "day_completion_acks", ["user_id"])
    with op.batch_alter_table("coach_preferences") as batch:
        batch.add_column(sa.Column("review_reminder_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("review_reminder_time", sa.String(5), nullable=False, server_default="20:00"))
        batch.add_column(sa.Column("review_snoozed_until_utc", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("review_snoozed_local_day", sa.Date(), nullable=True))


def downgrade():
    with op.batch_alter_table("coach_preferences") as batch:
        batch.drop_column("review_snoozed_local_day")
        batch.drop_column("review_snoozed_until_utc")
        batch.drop_column("review_reminder_time")
        batch.drop_column("review_reminder_enabled")
    op.drop_index("ix_day_completion_acks_user_id", table_name="day_completion_acks")
    op.drop_table("day_completion_acks")
