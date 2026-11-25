"""Account-owned daily persona preview budgets.
Revision ID: 20261111_64
Revises: 20261110_63
"""
from alembic import op
import sqlalchemy as sa
revision = "20261111_64"
down_revision = "20261110_63"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("coach_persona_preview_usage",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("local_date", sa.Date(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.CheckConstraint("calls >= 0", name="ck_persona_preview_calls"))

def downgrade():
    op.drop_table("coach_persona_preview_usage")
