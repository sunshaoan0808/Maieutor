"""Persist user interface locale for background coaching and reminders.

Revision ID: 20261013_48
Revises: 20261013_47
"""
from alembic import op
import sqlalchemy as sa

revision = "20261013_48"
down_revision = "20261013_47"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("locale", sa.String(10), nullable=False, server_default="zh-CN"))


def downgrade():
    op.drop_column("users", "locale")
