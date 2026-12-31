"""Persist per-user, per-provider model availability observations.

Revision ID: 20261206_87
Revises: 20261128_86
"""
from alembic import op
import sqlalchemy as sa

revision = "20261206_87"
down_revision = "20261128_86"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("ai_model_preferences") as batch_op:
        batch_op.add_column(sa.Column("availability_status", sa.String(20), nullable=True))
        batch_op.add_column(sa.Column("availability_reason", sa.String(80), nullable=True))
        batch_op.add_column(sa.Column("availability_checked_at", sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table("ai_model_preferences") as batch_op:
        batch_op.drop_column("availability_checked_at")
        batch_op.drop_column("availability_reason")
        batch_op.drop_column("availability_status")
