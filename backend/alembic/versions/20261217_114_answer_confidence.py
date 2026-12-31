"""Store pre-answer confidence on wrong questions for review prioritization."""
from alembic import op
import sqlalchemy as sa


revision = "20261217_114_answer_confidence"
down_revision = "20261217_113_ai_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "wrong_questions",
        sa.Column("answer_confidence", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("wrong_questions", "answer_confidence")
