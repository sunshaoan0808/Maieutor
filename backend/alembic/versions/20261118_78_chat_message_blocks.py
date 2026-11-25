"""Attach versioned display blocks to account-owned chat messages."""
from alembic import op
import sqlalchemy as sa

revision = "20261118_78"
down_revision = "20261118_77"
branch_labels = None
depends_on = None


def _begin_sqlite_ddl_transaction():
    context = op.get_context()
    if context.dialect.name == "sqlite" and not context.as_sql:
        bind = op.get_bind()
        if not bind.connection.driver_connection.in_transaction:
            bind.exec_driver_sql("BEGIN")


def upgrade():
    _begin_sqlite_ddl_transaction()
    op.create_index("uq_chat_conversation_owner_identity", "chat_conversations", ["user_id", "id"], unique=True)
    op.create_index("uq_chat_message_conversation_identity", "chat_messages", ["conversation_id", "id"], unique=True)
    op.create_table(
        "chat_message_blocks",
        sa.Column("conversation_id", sa.Integer, primary_key=True),
        sa.Column("block_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("source_message_id", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("payload", sa.JSON(none_as_null=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id", "conversation_id"], ["chat_conversations.user_id", "chat_conversations.id"],
            name="fk_chat_block_owner_conversation", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "source_message_id"], ["chat_messages.conversation_id", "chat_messages.id"],
            name="fk_chat_block_conversation_message", ondelete="CASCADE",
        ),
        sa.CheckConstraint("version >= 1", name="ck_chat_block_version"),
    )
    op.create_index("ix_chat_message_blocks_user_id", "chat_message_blocks", ["user_id"])
    op.create_index("ix_chat_message_blocks_source_message_id", "chat_message_blocks", ["source_message_id"])


def downgrade():
    _begin_sqlite_ddl_transaction()
    op.drop_table("chat_message_blocks")
    op.drop_index("uq_chat_message_conversation_identity", table_name="chat_messages")
    op.drop_index("uq_chat_conversation_owner_identity", table_name="chat_conversations")
