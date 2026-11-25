"""U2 optional email verification and email change.

Revision ID: 20261014_50
Revises: 20261014_49
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_50"
down_revision = "20261014_49"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("pending_email", sa.String(length=200), nullable=True))


def downgrade():
    op.drop_column("users", "pending_email")
    op.drop_column("users", "email_verified_at")
