"""Add hot-path composite indexes on chat_turns and chat_tool_calls.

Revision ID: 20261218_107
Revises: 20261217_106
"""
from alembic import op
import sqlalchemy as sa

revision = '20261218_107'
down_revision = '20261217_106'
branch_labels = None
depends_on = None

INDEXES = (
    ('chat_turns', 'ix_chat_turns_user_conv_updated', ['user_id', 'conversation_id', 'updated_at']),
    ('chat_turns', 'ix_chat_turns_conv_status', ['conversation_id', 'status']),
    ('chat_tool_calls', 'ix_chat_tool_calls_user_created', ['user_id', 'created_at']),
)


def _existing_index_names(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {idx['name'] for idx in inspector.get_indexes(table) if idx.get('name')}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for table, name, cols in INDEXES:
        if table not in tables:
            continue
        if name not in _existing_index_names(table):
            op.create_index(name, table, cols)


def downgrade() -> None:
    for table, name, _cols in reversed(INDEXES):
        if name in _existing_index_names(table):
            op.drop_index(name, table_name=table)
