"""Scope token limits to individual user models; optional tool-intent routing.

Revision ID: 20261122_80
Revises: 20261121_79
"""
from alembic import op
import sqlalchemy as sa

revision = '20261122_80'
down_revision = '20261121_79'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'ai_model_preferences',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('provider_name', sa.String(50), nullable=False),
        sa.Column('model', sa.String(255), nullable=False),
        sa.Column('max_context_tokens', sa.Integer(), nullable=True),
        sa.Column('max_output_tokens', sa.Integer(), nullable=True),
        sa.UniqueConstraint('user_id', 'provider_name', 'model', name='uq_ai_model_preferences_owner_model'),
    )
    op.create_index('ix_ai_model_preferences_user_id', 'ai_model_preferences', ['user_id'])
    op.create_table(
        'ai_tool_router_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('provider_name', sa.String(50), nullable=True),
        sa.Column('model', sa.String(255), nullable=True),
        sa.UniqueConstraint('user_id', name='uq_ai_tool_router_settings_owner'),
    )
    op.create_index('ix_ai_tool_router_settings_user_id', 'ai_tool_router_settings', ['user_id'])

    # Copy existing limits to the original model, but leave legacy columns
    # untouched for a safe old-image rollback. The new runtime never reads
    # those shared columns, so other models cannot accidentally inherit them.
    op.execute(sa.text('''
        INSERT INTO ai_model_preferences (user_id, provider_name, model, max_context_tokens, max_output_tokens)
        SELECT user_id, provider_name, model, max_context_tokens, max_output_tokens
        FROM ai_provider_settings
        WHERE model IS NOT NULL AND model <> ''
          AND (max_context_tokens IS NOT NULL OR max_output_tokens IS NOT NULL)
    '''))


def downgrade():
    # The legacy connection-level columns were never changed, so an old-image
    # rollback can still use them. User-added new model overrides require a
    # backup before intentionally downgrading this schema.
    op.drop_index('ix_ai_tool_router_settings_user_id', table_name='ai_tool_router_settings')
    op.drop_table('ai_tool_router_settings')
    op.drop_index('ix_ai_model_preferences_user_id', table_name='ai_model_preferences')
    op.drop_table('ai_model_preferences')
