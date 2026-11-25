"""Structured conversation digest and graded memory metadata.

Revision ID: 20261012_43
Revises: 20261012_42
"""
from alembic import op
import sqlalchemy as sa

revision = '20261012_43'
down_revision = '20261012_42'
branch_labels = None
depends_on = None


def upgrade():
    for name, kind in (
        ('digest_until_message_id', sa.Integer()),
        ('decisions', sa.Text()),
        ('open_questions', sa.Text()),
        ('topics', sa.Text()),
        ('digest_model', sa.String(255)),
        ('digest_at', sa.DateTime()),
    ):
        op.add_column('conversation_summaries', sa.Column(name, kind))
    for name, kind in (
        ('confirmed_by', sa.String(12)),
        ('memory_kind', sa.String(12)),
        ('importance', sa.String(12)),
    ):
        op.add_column('user_memories', sa.Column(name, kind))
    op.create_table(
        'chat_memory_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('chat_conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('message_id', sa.Integer(), sa.ForeignKey('chat_messages.id', ondelete='SET NULL')),
        sa.Column('memory_id', sa.Integer(), sa.ForeignKey('user_memories.id', ondelete='CASCADE'), nullable=False),
        sa.Column('action', sa.String(24), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )
    for field in ('user_id', 'conversation_id', 'message_id'):
        op.create_index(f'ix_chat_memory_events_{field}', 'chat_memory_events', [field])


def downgrade():
    for field in ('message_id', 'conversation_id', 'user_id'):
        op.drop_index(f'ix_chat_memory_events_{field}', table_name='chat_memory_events')
    op.drop_table('chat_memory_events')
    for field in ('importance', 'memory_kind', 'confirmed_by'):
        op.drop_column('user_memories', field)
    for field in ('digest_at', 'digest_model', 'topics', 'open_questions',
                  'decisions', 'digest_until_message_id'):
        op.drop_column('conversation_summaries', field)
