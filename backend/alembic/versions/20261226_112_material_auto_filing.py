"""Add material auto-filing support: folder_source, material_filing_batches, and coach preference.

Revision ID: 20261226_112
Revises: 20261226_111
Create Date: 2026-12-26 16:25:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261226_112"
down_revision = "20261226_111"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "materials" in tables:
        mat_cols = {c["name"] for c in inspector.get_columns("materials")}
        if "folder_source" not in mat_cols:
            op.add_column(
                "materials",
                sa.Column(
                    "folder_source",
                    sa.String(length=16),
                    nullable=False,
                    server_default="auto",
                ),
            )

    if "coach_preferences" in tables:
        pref_cols = {c["name"] for c in inspector.get_columns("coach_preferences")}
        if "auto_file_materials" not in pref_cols:
            op.add_column(
                "coach_preferences",
                sa.Column(
                    "auto_file_materials",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.true(),
                ),
            )

    if "material_filing_batches" not in tables:
        op.create_table(
            "material_filing_batches",
            sa.Column("id", sa.String(length=40), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="applied"),
            sa.Column("items_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("reverted_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_material_filing_batches_user", "material_filing_batches", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "material_filing_batches" in tables:
        op.drop_table("material_filing_batches")

    if "coach_preferences" in tables:
        pref_cols = {c["name"] for c in inspector.get_columns("coach_preferences")}
        if "auto_file_materials" in pref_cols:
            with op.batch_alter_table("coach_preferences") as batch_op:
                batch_op.drop_column("auto_file_materials")

    if "materials" in tables:
        mat_cols = {c["name"] for c in inspector.get_columns("materials")}
        if "folder_source" in mat_cols:
            with op.batch_alter_table("materials") as batch_op:
                batch_op.drop_column("folder_source")
