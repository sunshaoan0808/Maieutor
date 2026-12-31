"""merge upstream migration branches

Revision ID: 20261220_121
Revises: 20261209_94, 20261217_106, 20261219_120
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261220_121"
down_revision: Union[str, Sequence[str], None] = ("20261209_94", "20261217_106", "20261219_120")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FOREIGN_KEYS = (
    ("anki_cards", "chapter_id", "chapters"),
    ("anki_cards", "source_conversation_id", "chat_conversations"),
    ("anki_cards", "concept_id", "concepts"),
    ("wrong_questions", "source_conversation_id", "chat_conversations"),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    by_table: dict[str, list[tuple[str, str]]] = {}
    for table, column, referred in _FOREIGN_KEYS:
        if table not in tables:
            continue
        existing = {
            ((fk.get("constrained_columns") or [None])[0], fk.get("referred_table"))
            for fk in inspector.get_foreign_keys(table)
        }
        if (column, referred) not in existing:
            by_table.setdefault(table, []).append((column, referred))
    for table, fks in by_table.items():
        with op.batch_alter_table(table) as batch:
            for column, referred in fks:
                batch.create_foreign_key(
                    f"fk_{table}_{column}_{referred}", referred, [column], ["id"], ondelete="SET NULL"
                )


def downgrade() -> None:
    pass
