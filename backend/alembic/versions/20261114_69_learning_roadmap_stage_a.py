"""Stage A: diagnostic runs and immutable confirmed learning-roadmap versions.

Revision ID: 20261114_69
Revises: 20261113_68
"""
from alembic import op
import sqlalchemy as sa

revision = "20261114_69"
down_revision = "20261113_68"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "diagnostic_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("direction_key", sa.String(40), nullable=False),
        sa.Column("coverage", sa.JSON(), nullable=False),
        sa.Column("prompt_version", sa.String(50), nullable=False, server_default="roadmap-diagnostic-v1"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_diagnostic_runs_user_id", "diagnostic_runs", ["user_id"])
    op.create_index("ix_diagnostic_runs_goal_id", "diagnostic_runs", ["goal_id"])
    op.create_index("ix_diagnostic_runs_conversation_id", "diagnostic_runs", ["conversation_id"])
    op.create_index("ix_diagnostic_runs_user_goal_status", "diagnostic_runs", ["user_id", "goal_id", "status"])
    op.create_index(
        "uq_diagnostic_runs_active_goal", "diagnostic_runs", ["user_id", "goal_id"],
        unique=True, sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "learning_roadmap_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("diagnostic_run_id", sa.Integer(), sa.ForeignKey("diagnostic_runs.id", ondelete="SET NULL")),
        sa.Column("base_version_id", sa.Integer(), sa.ForeignKey("learning_roadmap_versions.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("direction_key", sa.String(40), nullable=False),
        sa.Column("target_level", sa.String(80)),
        sa.Column("template_version", sa.String(50), nullable=False),
        sa.Column("generation_reason", sa.String(80), nullable=False, server_default="diagnostic"),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("stages_nodes_snapshot", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("preview_hash", sa.String(64), nullable=False),
        sa.Column("ai_summary", sa.Text()),
        sa.Column("decision", sa.JSON()),
        sa.Column("auto_shift_unlocked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("confirmed_at", sa.DateTime()),
        sa.Column("archived_at", sa.DateTime()),
        sa.UniqueConstraint("user_id", "goal_id", "version", name="uq_roadmap_version_goal_seq"),
    )
    op.create_index("ix_learning_roadmap_versions_user_id", "learning_roadmap_versions", ["user_id"])
    op.create_index("ix_learning_roadmap_versions_goal_id", "learning_roadmap_versions", ["goal_id"])
    op.create_index("ix_learning_roadmap_versions_diagnostic_run_id", "learning_roadmap_versions", ["diagnostic_run_id"])
    op.create_index("ix_roadmap_versions_user_goal_status", "learning_roadmap_versions", ["user_id", "goal_id", "status"])
    op.create_index(
        "uq_roadmap_versions_active_goal", "learning_roadmap_versions", ["user_id", "goal_id"],
        unique=True, sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade():
    op.drop_index("uq_roadmap_versions_active_goal", table_name="learning_roadmap_versions")
    op.drop_index("ix_roadmap_versions_user_goal_status", table_name="learning_roadmap_versions")
    op.drop_index("ix_learning_roadmap_versions_diagnostic_run_id", table_name="learning_roadmap_versions")
    op.drop_index("ix_learning_roadmap_versions_goal_id", table_name="learning_roadmap_versions")
    op.drop_index("ix_learning_roadmap_versions_user_id", table_name="learning_roadmap_versions")
    op.drop_table("learning_roadmap_versions")

    op.drop_index("uq_diagnostic_runs_active_goal", table_name="diagnostic_runs")
    op.drop_index("ix_diagnostic_runs_user_goal_status", table_name="diagnostic_runs")
    op.drop_index("ix_diagnostic_runs_conversation_id", table_name="diagnostic_runs")
    op.drop_index("ix_diagnostic_runs_goal_id", table_name="diagnostic_runs")
    op.drop_index("ix_diagnostic_runs_user_id", table_name="diagnostic_runs")
    op.drop_table("diagnostic_runs")
