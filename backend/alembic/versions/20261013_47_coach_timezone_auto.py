"""Track whether the learner's timezone should follow the browser.

Existing timezone values may have been auto-set or manually entered; treat all
existing rows as automatic until the user explicitly switches to manual mode.

Revision ID: 20261013_47
Revises: 20261012_46
"""
from alembic import op
import sqlalchemy as sa

revision = "20261013_47"
down_revision = "20261012_46"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("coach_preferences", sa.Column("time_zone_auto", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column("coach_preferences", "time_zone_auto")
