"""Persist learned AI model capability metadata without storing credentials.

Revision ID: 20261012_41
Revises: 20261011_40
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_41'
down_revision = '20261011_40'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'ai_model_capabilities',
        sa.Column('base_url_hash', sa.String(length=64), primary_key=True),
        sa.Column('model', sa.String(length=255), primary_key=True),
        sa.Column('context_window', sa.Integer(), nullable=True),
        sa.Column('max_output', sa.Integer(), nullable=True),
        sa.Column('supports_tools', sa.Boolean(), nullable=True),
        sa.Column('supports_parallel_tools', sa.Boolean(), nullable=True),
        sa.Column('supports_images', sa.Boolean(), nullable=True),
        sa.Column('thinking', sa.Boolean(), nullable=True),
        sa.Column('prompt_cache', sa.String(length=16), nullable=True),
        sa.Column('unsupported_parameters', sa.Text(), nullable=False, server_default='[]'),
        sa.Column('sources', sa.Text(), nullable=False, server_default='{}'),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('ai_model_capabilities')
