"""D1 explicit preview and confirmation persistence.

Revision ID: 20261014_55
Revises: 20261014_54
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_55"
down_revision = "20261014_54"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "study_plan_proposals",
        sa.Column("id",sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("users.id",ondelete="CASCADE"),nullable=False),
        sa.Column("source",sa.String(30),nullable=False),
        sa.Column("material_id",sa.Integer(),sa.ForeignKey("materials.id",ondelete="SET NULL")),
        sa.Column("goal_id",sa.Integer(),sa.ForeignKey("goals.id",ondelete="SET NULL")),
        sa.Column("conversation_id",sa.Integer(),sa.ForeignKey("chat_conversations.id",ondelete="SET NULL")),
        sa.Column("turn_id",sa.String(100)),
        sa.Column("tool_call_id",sa.String(100)),
        sa.Column("status",sa.String(20),nullable=False,server_default="pending"),
        sa.Column("revision",sa.Integer(),nullable=False,server_default="1"),
        sa.Column("preview_hash",sa.String(64)),
        sa.Column("material_content_hash",sa.String(64)),
        sa.Column("outline_revision",sa.String(64)),
        sa.Column("goal_sync_version",sa.Integer()),
        sa.Column("payload",sa.JSON(),nullable=False),
        sa.Column("decision",sa.JSON()),
        sa.Column("result",sa.JSON()),
        sa.Column("created_at",sa.DateTime(),nullable=False,server_default=sa.func.now()),
        sa.Column("decided_at",sa.DateTime()),
        sa.Column("expires_at",sa.DateTime(),nullable=False),
    )
    op.create_index("ix_study_plan_proposals_user", "study_plan_proposals",["user_id"])
    op.create_index("ix_study_plan_proposals_user_material","study_plan_proposals",["user_id","material_id"])
    op.create_index(
        "uq_study_plan_proposals_one_pending_material",
        "study_plan_proposals",["user_id","material_id"],
        unique=True,
        sqlite_where=sa.text("source='material_start' AND status='pending'"),
        postgresql_where=sa.text("source='material_start' AND status='pending'"),
    )
    op.create_index(
        "uq_study_plan_proposals_coach_identity",
        "study_plan_proposals",["user_id","conversation_id","turn_id","tool_call_id"],
        unique=True,
    )
    op.add_column("goals",sa.Column("plan_weekdays",sa.String(20)))
    op.add_column("goals",sa.Column("plan_per_session",sa.Integer()))


def downgrade():
    op.drop_column("goals","plan_per_session")
    op.drop_column("goals","plan_weekdays")
    op.drop_index("uq_study_plan_proposals_coach_identity",table_name="study_plan_proposals")
    op.drop_index("uq_study_plan_proposals_one_pending_material",table_name="study_plan_proposals")
    op.drop_index("ix_study_plan_proposals_user_material",table_name="study_plan_proposals")
    op.drop_index("ix_study_plan_proposals_user",table_name="study_plan_proposals")
    op.drop_table("study_plan_proposals")
