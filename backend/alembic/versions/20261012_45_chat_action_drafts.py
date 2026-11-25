"""Chat tool proposals persisted until user confirms or dismisses.

Revision ID: 20261012_45
Revises: 20261012_44
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_45'
down_revision = '20261012_44'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'chat_action_drafts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('chat_conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('message_id', sa.Integer(), sa.ForeignKey('chat_messages.id', ondelete='SET NULL')),
        sa.Column('turn_id', sa.String(64), nullable=False),
        sa.Column('tool_call_id', sa.String(128), nullable=False),
        sa.Column('intent', sa.String(40), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='pending'),
        sa.Column('result_ref', sa.Text()),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        sa.Column('decided_at', sa.DateTime()),
        sa.UniqueConstraint('user_id', 'conversation_id', 'turn_id',
                            'tool_call_id', name='uq_chat_action_draft_call'),
    )
    for name in ('user_id', 'conversation_id', 'message_id'):
        op.create_index(f'ix_chat_action_drafts_{name}', 'chat_action_drafts', [name])


def downgrade():
    for name in ('message_id', 'conversation_id', 'user_id'):
        op.drop_index(f'ix_chat_action_drafts_{name}', table_name='chat_action_drafts')
    op.drop_table('chat_action_drafts')
