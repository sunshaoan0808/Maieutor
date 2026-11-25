"""M6/M7 coach journal and overnight memory replay.

Revision ID: 20261113_67
Revises: 20261111_66
"""
from alembic import op
import sqlalchemy as sa

revision = "20261113_67"
down_revision = "20261111_66"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("coach_preferences", sa.Column("sleep_consolidation_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.create_table(
        "memory_sleep_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("input_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_memory_ids", sa.JSON(), nullable=False),
        sa.Column("staged_memory_ids", sa.JSON(), nullable=False),
        sa.Column("suppressed_fingerprints", sa.JSON(), nullable=False),
        sa.Column("dropped_sensitive_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_summary", sa.String(255)),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime()),
        sa.UniqueConstraint("user_id", "local_date", name="uq_memory_sleep_user_date"),
    )
    op.create_index("ix_memory_sleep_runs_user_id", "memory_sleep_runs", ["user_id"])
    op.create_index("ix_memory_sleep_runs_local_date", "memory_sleep_runs", ["local_date"])
    op.create_table(
        "coach_journal_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("persona_id", sa.String(40)),
        sa.Column("sleep_run_id", sa.Integer(), sa.ForeignKey("memory_sleep_runs.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "local_date", name="uq_coach_journal_user_date"),
    )
    op.create_index("ix_coach_journal_entries_user_id", "coach_journal_entries", ["user_id"])
    op.create_index("ix_coach_journal_entries_local_date", "coach_journal_entries", ["local_date"])


def downgrade():
    op.drop_index("ix_coach_journal_entries_local_date", table_name="coach_journal_entries")
    op.drop_index("ix_coach_journal_entries_user_id", table_name="coach_journal_entries")
    op.drop_table("coach_journal_entries")
    op.drop_index("ix_memory_sleep_runs_local_date", table_name="memory_sleep_runs")
    op.drop_index("ix_memory_sleep_runs_user_id", table_name="memory_sleep_runs")
    op.drop_table("memory_sleep_runs")
    op.drop_column("coach_preferences", "sleep_consolidation_enabled")
