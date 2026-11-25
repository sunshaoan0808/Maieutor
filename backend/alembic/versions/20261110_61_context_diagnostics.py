"""Persist content-free context selections on existing turns.

Revision ID: 20261110_61
Revises: 20261021_60
"""
from alembic import op
import sqlalchemy as sa

revision = "20261110_61"
down_revision = "20261021_60"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_turns", sa.Column("context_diagnostics", sa.Text(), nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("chat_turns", "context_diagnostics")
