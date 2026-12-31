"""Add message variant preservation columns to chat_messages.

Revision ID: 20261227_113
Revises: 20261226_112
Create Date: 2026-12-27 02:30:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261227_113"
down_revision = "20261226_112"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_chat_messages_conv_variant_group"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "chat_messages" not in tables:
        return

    cols = {c["name"] for c in inspector.get_columns("chat_messages")}
    if "variant_group_id" not in cols:
        op.add_column(
            "chat_messages",
            sa.Column("variant_group_id", sa.String(length=36), nullable=True),
        )
    if "variant_index" not in cols:
        op.add_column(
            "chat_messages",
            sa.Column(
                "variant_index",
                sa.Integer(),
                nullable=False,
                server_default="1",
            ),
        )
    if "is_active_variant" not in cols:
        op.add_column(
            "chat_messages",
            sa.Column(
                "is_active_variant",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
        )

    indexes = {idx["name"] for idx in inspector.get_indexes("chat_messages")}
    if INDEX_NAME not in indexes:
        op.create_index(
            INDEX_NAME,
            "chat_messages",
            ["conversation_id", "variant_group_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "chat_messages" not in tables:
        return

    indexes = {idx["name"] for idx in inspector.get_indexes("chat_messages")}
    if INDEX_NAME in indexes:
        op.drop_index(INDEX_NAME, table_name="chat_messages")

    cols = {c["name"] for c in inspector.get_columns("chat_messages")}
    cols_to_drop = [
        name
        for name in ("is_active_variant", "variant_index", "variant_group_id")
        if name in cols
    ]
    if cols_to_drop:
        with op.batch_alter_table("chat_messages") as batch_op:
            for name in cols_to_drop:
                batch_op.drop_column(name)
