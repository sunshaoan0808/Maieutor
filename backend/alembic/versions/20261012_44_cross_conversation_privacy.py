"""Coach cross-thread privacy preference, default enabled.

Revision ID: 20261012_44
Revises: 20261012_43
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_44'
down_revision = '20261012_43'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('coach_preferences',
                  sa.Column('cross_conversation_enabled', sa.Boolean(),
                            nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column('coach_preferences', 'cross_conversation_enabled')
