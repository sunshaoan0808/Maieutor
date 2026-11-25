"""Add reversible recall statistics without changing memory declarations.

Revision ID: 20261110_62
Revises: 20261110_61
"""
from alembic import op
import sqlalchemy as sa

revision = "20261110_62"
down_revision = "20261110_61"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_memories", sa.Column("last_recalled_at", sa.DateTime(), nullable=True))
    op.add_column("user_memories", sa.Column("recall_count", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("user_memories", "recall_count")
    op.drop_column("user_memories", "last_recalled_at")
