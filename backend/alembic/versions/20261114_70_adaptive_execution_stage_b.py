"""Stage B: availability, adaptive task fields, and manual study time.

Revision ID: 20261114_70
Revises: 20261114_69
"""
from alembic import op
import sqlalchemy as sa

revision = "20261114_70"
down_revision = "20261114_69"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "learning_availability",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("time_zone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("default_minutes", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("weekday_minutes", sa.JSON(), nullable=False),
        sa.Column("auto_shift_unlocked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("planning_mode", sa.String(20), nullable=False, server_default="legacy"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_auto_shift_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "goal_id", name="uq_learning_availability_user_goal"),
        sa.CheckConstraint("default_minutes >= 0 AND default_minutes <= 1440", name="ck_learning_availability_default_minutes"),
    )
    op.create_index("ix_learning_availability_user_id", "learning_availability", ["user_id"])
    op.create_index("ix_learning_availability_goal_id", "learning_availability", ["goal_id"])
    op.create_index("ix_learning_availability_user_mode", "learning_availability", ["user_id", "planning_mode"])

    op.create_table(
        "learning_day_overrides",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("available_minutes", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "goal_id", "local_date", name="uq_learning_day_override_user_goal_date"),
        sa.CheckConstraint("available_minutes >= 0 AND available_minutes <= 1440", name="ck_learning_day_override_minutes"),
    )
    op.create_index("ix_learning_day_overrides_user_id", "learning_day_overrides", ["user_id"])
    op.create_index("ix_learning_day_overrides_goal_id", "learning_day_overrides", ["goal_id"])
    op.create_index("ix_learning_day_override_goal_date", "learning_day_overrides", ["goal_id", "local_date"])

    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("roadmap_version_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("roadmap_node_key", sa.String(100), nullable=True))
        batch.add_column(sa.Column("estimated_minutes", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("estimate_source", sa.String(40), nullable=True))
        batch.add_column(sa.Column("planner_origin", sa.String(30), nullable=True))
        batch.add_column(sa.Column("date_locked", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("planning_idempotency_key", sa.String(120), nullable=True))
        batch.create_foreign_key(
            "fk_tasks_roadmap_version_id",
            "learning_roadmap_versions",
            ["roadmap_version_id"], ["id"], ondelete="SET NULL",
        )
        batch.create_index("ix_tasks_roadmap_version_id", ["roadmap_version_id"])
        batch.create_index("ix_tasks_roadmap_node_key", ["roadmap_node_key"])
        batch.create_index("ix_tasks_planner_origin", ["planner_origin"])
        batch.create_index(
            "uq_tasks_goal_planning_key",
            ["goal_id", "planning_idempotency_key"], unique=True,
        )

    op.create_table(
        "manual_study_time_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("roadmap_node_key", sa.String(100), nullable=True),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("time_precision", sa.String(20), nullable=False, server_default="date_total"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("client_record_id", sa.String(100), nullable=False),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "client_record_id", name="uq_manual_study_time_user_client"),
        sa.CheckConstraint("minutes > 0 AND minutes <= 1440", name="ck_manual_study_time_minutes"),
    )
    op.create_index("ix_manual_study_time_entries_user_id", "manual_study_time_entries", ["user_id"])
    op.create_index("ix_manual_study_time_entries_goal_id", "manual_study_time_entries", ["goal_id"])
    op.create_index("ix_manual_study_time_entries_task_id", "manual_study_time_entries", ["task_id"])
    op.create_index("ix_manual_study_time_entries_roadmap_node_key", "manual_study_time_entries", ["roadmap_node_key"])
    op.create_index("ix_manual_study_time_goal_date", "manual_study_time_entries", ["goal_id", "local_date"])
    op.create_index("ix_manual_study_time_user_voided", "manual_study_time_entries", ["user_id", "voided_at"])


def downgrade():
    op.drop_index("ix_manual_study_time_user_voided", table_name="manual_study_time_entries")
    op.drop_index("ix_manual_study_time_goal_date", table_name="manual_study_time_entries")
    op.drop_index("ix_manual_study_time_entries_roadmap_node_key", table_name="manual_study_time_entries")
    op.drop_index("ix_manual_study_time_entries_task_id", table_name="manual_study_time_entries")
    op.drop_index("ix_manual_study_time_entries_goal_id", table_name="manual_study_time_entries")
    op.drop_index("ix_manual_study_time_entries_user_id", table_name="manual_study_time_entries")
    op.drop_table("manual_study_time_entries")

    with op.batch_alter_table("tasks") as batch:
        batch.drop_index("uq_tasks_goal_planning_key")
        batch.drop_index("ix_tasks_planner_origin")
        batch.drop_index("ix_tasks_roadmap_node_key")
        batch.drop_index("ix_tasks_roadmap_version_id")
        batch.drop_constraint("fk_tasks_roadmap_version_id", type_="foreignkey")
        batch.drop_column("planning_idempotency_key")
        batch.drop_column("date_locked")
        batch.drop_column("planner_origin")
        batch.drop_column("estimate_source")
        batch.drop_column("estimated_minutes")
        batch.drop_column("roadmap_node_key")
        batch.drop_column("roadmap_version_id")

    op.drop_index("ix_learning_day_override_goal_date", table_name="learning_day_overrides")
    op.drop_index("ix_learning_day_overrides_goal_id", table_name="learning_day_overrides")
    op.drop_index("ix_learning_day_overrides_user_id", table_name="learning_day_overrides")
    op.drop_table("learning_day_overrides")

    op.drop_index("ix_learning_availability_user_mode", table_name="learning_availability")
    op.drop_index("ix_learning_availability_goal_id", table_name="learning_availability")
    op.drop_index("ix_learning_availability_user_id", table_name="learning_availability")
    op.drop_table("learning_availability")
