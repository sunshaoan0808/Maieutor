"""Add user_id composite indexes on ai_provider_settings and ai_routing_settings.

Revision ID: 20261218_108
Revises: 20261218_116_anki_source_ref
"""
from alembic import op
import sqlalchemy as sa

revision = '20261218_108'
down_revision = '20261218_116_anki_source_ref'
branch_labels = None
depends_on = None

INDEXES = (
    ('ai_provider_settings', 'ix_ai_provider_settings_user_active', ['user_id', 'is_active']),
    ('ai_routing_settings', 'ix_ai_routing_settings_user_scenario', ['user_id', 'scenario']),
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
