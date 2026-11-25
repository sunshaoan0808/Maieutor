"""Allow archiving individual chat conversations without deleting messages.

Revision ID: 20261115_71
Revises: 20261114_70
"""
from alembic import op
import sqlalchemy as sa

revision = "20261115_71"
down_revision = "20261114_70"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "chat_conversations",
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("chat_conversations", "is_archived")
