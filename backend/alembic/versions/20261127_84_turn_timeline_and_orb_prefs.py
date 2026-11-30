"""Add interleaved turn timeline and customizable coach orb preferences.

Revision ID: 20261127_84
Revises: 20261127_83
"""
from alembic import op
import sqlalchemy as sa

revision = "20261127_84"
down_revision = "20261127_83"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_turns", sa.Column("timeline", sa.Text(), nullable=True))
    op.add_column("coach_preferences", sa.Column("orb_name", sa.String(40), nullable=True))
    op.add_column("coach_preferences", sa.Column("orb_avatar_url", sa.String(500), nullable=True))
    op.add_column(
        "coach_preferences",
        sa.Column("orb_style", sa.String(24), nullable=False, server_default="classic"),
    )


def downgrade():
    op.drop_column("coach_preferences", "orb_style")
    op.drop_column("coach_preferences", "orb_avatar_url")
    op.drop_column("coach_preferences", "orb_name")
    op.drop_column("chat_turns", "timeline")
