"""Per-user coach tool-round upper bound.

Revision ID: 20261012_46
Revises: 20261012_45
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_46'
down_revision = '20261012_45'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('coach_preferences',
                  sa.Column('max_tool_rounds', sa.Integer(),
                            nullable=False, server_default='30'))


def downgrade():
    op.drop_column('coach_preferences', 'max_tool_rounds')
