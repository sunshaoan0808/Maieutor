"""Add source_ref column to notes and tasks for unified provenance snapshots.

Revision ID: 20261226_113
Revises: 20261220_110
Create Date: 2026-12-26 00:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "20261226_113"
down_revision = "20261220_110"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # notes 表
    if "notes" in tables:
        # 检查列是否已存在
        columns = {col["name"] for col in inspector.get_columns("notes")}
        if "source_ref" not in columns:
            # SQLite 使用 batch_alter_table
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("notes") as batch_op:
                    batch_op.add_column(
                        sa.Column(
                            "source_ref",
                            sa.JSON(),
                            nullable=True,
                            comment="来源证据快照",
                        )
                    )
            else:
                op.add_column(
                    "notes",
                    sa.Column(
                        "source_ref",
                        sa.JSON(),
                        nullable=True,
                        comment="来源证据快照",
                    ),
                )

    # tasks 表
    if "tasks" in tables:
        columns = {col["name"] for col in inspector.get_columns("tasks")}
        if "source_ref" not in columns:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("tasks") as batch_op:
                    batch_op.add_column(
                        sa.Column(
                            "source_ref",
                            sa.JSON(),
                            nullable=True,
                            comment="来源证据快照",
                        )
                    )
            else:
                op.add_column(
                    "tasks",
                    sa.Column(
                        "source_ref",
                        sa.JSON(),
                        nullable=True,
                        comment="来源证据快照",
                    ),
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "notes" in tables:
        columns = {col["name"] for col in inspector.get_columns("notes")}
        if "source_ref" in columns:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("notes") as batch_op:
                    batch_op.drop_column("source_ref")
            else:
                op.drop_column("notes", "source_ref")

    if "tasks" in tables:
        columns = {col["name"] for col in inspector.get_columns("tasks")}
        if "source_ref" in columns:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("tasks") as batch_op:
                    batch_op.drop_column("source_ref")
            else:
                op.drop_column("tasks", "source_ref")
