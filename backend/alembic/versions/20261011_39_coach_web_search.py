"""Separate coach web-search permission from legacy Tavily enabled flag.

Revision ID: 20261011_39
Revises: 20261007_38
"""
from alembic import op
import sqlalchemy as sa

revision = "20261011_39"
down_revision = "20261007_38"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ai_search_settings",
        sa.Column("coach_web_search_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade():
    op.drop_column("ai_search_settings", "coach_web_search_enabled")
