"""Separate context compaction from memory and external conversation summaries.

Revision ID: 20261217_106
Revises: 20261217_105
"""
from alembic import op
import sqlalchemy as sa

revision = '20261217_106'
down_revision = '20261217_105'
branch_labels = None
depends_on = None

TABLE = 'conversation_summaries'
COLUMN = 'compaction_summary'


def upgrade() -> None:
    # The last writer of legacy summary is unknown. Keep MCP checkpoints and
    # all watermarks intact; rebuild compression from originals only on demand.
    if COLUMN not in {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}:
        op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    if COLUMN in {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}:
        op.drop_column(TABLE, COLUMN)
