"""Add structured learner context fields (occupation / level / goal)."""
from alembic import op
import sqlalchemy as sa


revision = "20261218_115_profile_ctx"
down_revision = "20261217_114_answer_confidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "learner_profiles",
        sa.Column("occupation", sa.String(length=60), nullable=False, server_default=""),
    )
    op.add_column(
        "learner_profiles",
        sa.Column(
            "knowledge_level",
            sa.String(length=16),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column(
        "learner_profiles",
        sa.Column("learning_goal", sa.String(length=200), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("learner_profiles", "learning_goal")
    op.drop_column("learner_profiles", "knowledge_level")
    op.drop_column("learner_profiles", "occupation")
