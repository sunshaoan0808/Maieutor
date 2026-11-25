"""Persist owner-scoped coach tool receipts and digest coverage cursor.

Revision ID: 20261012_42
Revises: 20261012_41
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_42'
down_revision = '20261012_41'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'chat_tool_calls',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('conversation_id', sa.Integer(),
                  sa.ForeignKey('chat_conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('message_id', sa.Integer(), sa.ForeignKey('chat_messages.id', ondelete='SET NULL')),
        sa.Column('turn_id', sa.String(64), nullable=False),
        sa.Column('call_id', sa.String(128), nullable=False),
        sa.Column('round', sa.Integer(), nullable=False),
        sa.Column('call_index', sa.Integer(), nullable=False),
        sa.Column('tool_name', sa.String(80), nullable=False),
        sa.Column('args', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('result_text', sa.Text(), nullable=False),
        sa.Column('result_digest', sa.String(300), nullable=False),
        sa.Column('sources', sa.Text(), nullable=False),
        sa.Column('draft_id', sa.Integer()),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'conversation_id', 'turn_id', 'call_id',
                            name='uq_chat_tool_call_turn'),
    )
    op.create_index('ix_chat_tool_calls_user_id', 'chat_tool_calls', ['user_id'])
    op.create_index('ix_chat_tool_calls_conversation_id', 'chat_tool_calls', ['conversation_id'])
    op.create_index('ix_chat_tool_calls_message_id', 'chat_tool_calls', ['message_id'])
    op.add_column('conversation_summaries', sa.Column('covers_until_message_id', sa.Integer()))
    op.add_column('chat_turns', sa.Column('stop_reason', sa.String(24)))


def downgrade():
    op.drop_column('chat_turns', 'stop_reason')
    op.drop_column('conversation_summaries', 'covers_until_message_id')
    op.drop_index('ix_chat_tool_calls_message_id', table_name='chat_tool_calls')
    op.drop_index('ix_chat_tool_calls_conversation_id', table_name='chat_tool_calls')
    op.drop_index('ix_chat_tool_calls_user_id', table_name='chat_tool_calls')
    op.drop_table('chat_tool_calls')
