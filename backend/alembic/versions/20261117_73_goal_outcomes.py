"""Add goal-aware outcome policy and delayed retest evidence tables.

Revision ID: 20261117_73
Revises: 20261115_72
"""
from alembic import op
import sqlalchemy as sa

revision = "20261117_73"
down_revision = "20261115_72"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_execution_resumes",
        sa.Column("source_turn_id", sa.String(36), sa.ForeignKey("chat_turns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("resumed_turn_id", sa.String(36), unique=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_chat_execution_resumes_user_id", "chat_execution_resumes", ["user_id"])
    op.create_table(
        "goal_outcome_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("source_material_id", sa.Integer(), sa.ForeignKey("materials.id", ondelete="SET NULL")),
        sa.Column("daily_remediation_limit", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("auto_schedule", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retest_delay_days", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("goal_id", name="uq_goal_outcome_policy_goal"),
    )
    op.create_index("ix_goal_outcome_policies_goal_id", "goal_outcome_policies", ["goal_id"])
    op.create_index("ix_goal_outcome_policies_user_id", "goal_outcome_policies", ["user_id"])
    op.create_table(
        "outcome_retests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("evaluation_id", sa.Integer(), sa.ForeignKey("output_evaluations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("question_id", sa.Integer(), sa.ForeignKey("questions.id", ondelete="SET NULL")),
        sa.Column("question_text", sa.Text()),
        sa.Column("source_ref", sa.JSON()),
        sa.Column("status", sa.String(24), nullable=False, server_default="scheduled"),
        sa.Column("response_text", sa.Text()),
        sa.Column("response_score", sa.Integer()),
        sa.Column("answer_without_hints", sa.Boolean()),
        sa.Column("evidence_kind", sa.String(30)),
        sa.Column("evidence_quality", sa.String(30)),
        sa.Column("linked_evaluation_id", sa.Integer(), sa.ForeignKey("output_evaluations.id", ondelete="SET NULL")),
        sa.Column("completed_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "evaluation_id", name="uq_outcome_retest_evaluation"),
    )
    op.create_index("ix_outcome_retests_user_id", "outcome_retests", ["user_id"])
    op.create_index("ix_outcome_retests_goal_id", "outcome_retests", ["goal_id"])
    op.create_index("ix_outcome_retests_due_owner", "outcome_retests", ["user_id", "due_date", "status"])


def downgrade():
    op.drop_index("ix_outcome_retests_due_owner", table_name="outcome_retests")
    op.drop_index("ix_outcome_retests_goal_id", table_name="outcome_retests")
    op.drop_index("ix_outcome_retests_user_id", table_name="outcome_retests")
    op.drop_table("outcome_retests")
    op.drop_index("ix_goal_outcome_policies_user_id", table_name="goal_outcome_policies")
    op.drop_index("ix_goal_outcome_policies_goal_id", table_name="goal_outcome_policies")
    op.drop_table("goal_outcome_policies")
    op.drop_index("ix_chat_execution_resumes_user_id", table_name="chat_execution_resumes")
    op.drop_table("chat_execution_resumes")
