"""Backfill source_ref snapshots for existing goal tasks with chapter_id.

Revision ID: 20261226_114
Revises: 20261226_113
Create Date: 2026-12-22 10:15:00
"""
from alembic import op
import sqlalchemy as sa
import json

revision = "20261226_114"
down_revision = "20261226_113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT t.id, c.material_id, t.chapter_id FROM tasks t "
            "JOIN chapters c ON c.id = t.chapter_id "
            "WHERE t.source_ref IS NULL AND c.material_id IS NOT NULL"
        )
    ).fetchall()
    is_pg = bind.dialect.name == "postgresql"
    sql = (
        "UPDATE tasks SET source_ref = CAST(:ref AS json) WHERE id = :id"
        if is_pg
        else "UPDATE tasks SET source_ref = :ref WHERE id = :id"
    )
    for task_id, material_id, chapter_id in rows:
        payload = json.dumps(
            {"v": 1, "material_id": int(material_id), "chapter_id": int(chapter_id)},
            ensure_ascii=False,
        )
        bind.execute(sa.text(sql), {"ref": payload, "id": int(task_id)})


def downgrade() -> None:
    # Data-only backfill; downgrade leaves existing snapshots untouched.
    pass
