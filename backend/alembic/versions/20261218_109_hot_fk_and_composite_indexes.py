"""Add missing FK and high-frequency composite indexes for hot tables.

Revision ID: 20261218_109
Revises: 20261218_107
"""
from alembic import op
import sqlalchemy as sa

revision = '20261218_109'
down_revision = '20261218_107'
branch_labels = None
depends_on = None

INDEXES = (
    ('note_links', 'ix_note_links_note_id', ['note_id']),
    ('note_links', 'ix_note_links_type_link_id', ['link_type', 'link_id']),
    ('chat_project_materials', 'ix_chat_project_materials_project_material', ['project_id', 'material_id']),
    ('chat_project_materials', 'ix_chat_project_materials_material_id', ['material_id']),
    ('pomodoros', 'ix_pomodoros_user_created_at', ['user_id', 'created_at']),
    ('learning_events', 'ix_learning_events_user_timestamp', ['user_id', 'timestamp']),
    ('tasks', 'ix_tasks_goal_status', ['goal_id', 'status']),
    ('agent_jobs', 'ix_agent_jobs_status_scheduled_for', ['status', 'scheduled_for']),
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
