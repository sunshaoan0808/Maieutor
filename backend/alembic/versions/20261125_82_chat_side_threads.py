"""Add chat_side_threads for temporary term-clarification side branches.

Revision ID: 20261125_82
Revises: 20261124_81
"""
from alembic import op
import sqlalchemy as sa

revision = "20261125_82"
down_revision = "20261124_81"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_side_threads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("material_id", sa.Integer(), sa.ForeignKey("materials.id", ondelete="SET NULL"), nullable=True),
        sa.Column("term", sa.String(200), nullable=False),
        sa.Column("source_excerpt", sa.Text(), nullable=True),
        sa.Column("messages_json", sa.JSON(), nullable=False),
        sa.Column("confusion_point", sa.String(400), nullable=True),
        sa.Column("resolution_summary", sa.String(500), nullable=True),
        sa.Column("review_prompt", sa.String(500), nullable=True),
        sa.Column("review_answer", sa.Text(), nullable=True),
        sa.Column("distill_model", sa.String(120), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("inject_main_context", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("anki_card_id", sa.Integer(), sa.ForeignKey("anki_cards.id", ondelete="SET NULL"), nullable=True),
        sa.Column("anki_dismissed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_chat_side_threads_user_id", "chat_side_threads", ["user_id"])
    op.create_index("ix_chat_side_threads_conversation_id", "chat_side_threads", ["conversation_id"])
    op.create_index("ix_side_threads_owner_conv", "chat_side_threads", ["user_id", "conversation_id", "updated_at"])
    op.create_index("ix_side_threads_owner_status", "chat_side_threads", ["user_id", "status", "updated_at"])


def downgrade():
    op.drop_index("ix_side_threads_owner_status", table_name="chat_side_threads")
    op.drop_index("ix_side_threads_owner_conv", table_name="chat_side_threads")
    op.drop_index("ix_chat_side_threads_conversation_id", table_name="chat_side_threads")
    op.drop_index("ix_chat_side_threads_user_id", table_name="chat_side_threads")
    op.drop_table("chat_side_threads")
