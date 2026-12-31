"""Scope expiring capability rejections to a user's saved AI connection.

Revision ID: 20261213_103
Revises: 20261211_102
"""
from alembic import op
import sqlalchemy as sa

revision = '20261213_103'
down_revision = '20261211_102'
branch_labels = None
depends_on = None

TABLE = 'ai_model_capability_rejections'


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    # Legacy rows have neither an owner nor a protocol; they cannot be backfilled.
    op.create_table(
        TABLE,
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('provider_id', sa.Integer(), sa.ForeignKey('ai_provider_settings.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('base_url_hash', sa.String(64), primary_key=True),
        sa.Column('protocol', sa.String(40), primary_key=True),
        sa.Column('model', sa.String(255), primary_key=True),
        sa.Column('capability', sa.String(64), primary_key=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
