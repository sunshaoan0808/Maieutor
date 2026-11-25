"""Store versioned daily teaching handoffs separately from learning evidence."""
import sqlalchemy as sa
from alembic import op

revision = "20261121_79"
down_revision = "20261118_78"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "learning_handoffs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("goal_id", sa.Integer(), sa.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("study_date", sa.Date(), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("goal_id", "study_date", name="uq_learning_handoff_goal_day"),
        sa.CheckConstraint("version >= 1", name="ck_learning_handoff_version"),
    )


def downgrade():
    op.drop_table("learning_handoffs")
