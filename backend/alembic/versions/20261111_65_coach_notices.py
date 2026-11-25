"""Account-owned dependency reminder display lease.
Revision ID: 20261111_65
Revises: 20261111_64
"""
from alembic import op
import sqlalchemy as sa
revision = "20261111_65"
down_revision = "20261111_64"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("coach_notice_states",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("dependency_ack_at", sa.DateTime(), nullable=False))

def downgrade():
    op.drop_table("coach_notice_states")
