"""Add reading mode to material_reading_progress (text offsets vs pdf page numbers).

Revision ID: 20261215_100
Revises: 20261214_99
"""
from alembic import op
import sqlalchemy as sa

revision = "20261215_100"
down_revision = "20261214_99"
branch_labels = None
depends_on = None


def _column_names(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {item["name"] for item in inspector.get_columns(table)}


def upgrade() -> None:
    if "material_reading_progress" not in sa.inspect(op.get_bind()).get_table_names():
        return
    if "mode" in _column_names("material_reading_progress"):
        return
    with op.batch_alter_table("material_reading_progress") as batch:
        batch.add_column(sa.Column("mode", sa.String(length=16), nullable=True))


def downgrade() -> None:
    if "mode" not in _column_names("material_reading_progress"):
        return
    with op.batch_alter_table("material_reading_progress") as batch:
        batch.drop_column("mode")
