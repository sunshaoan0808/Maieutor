"""Phase-3b: anchor cases, coach session state, lesson wakeups/settlements.

Revision ID: 20261219_120
Revises: 20261219_119
"""
from alembic import op
import sqlalchemy as sa

revision = "20261219_120"
down_revision = "20261219_119"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _owner_fk():
    return sa.ForeignKeyConstraint(
        ["user_id", "conversation_id"],
        ["chat_conversations.user_id", "chat_conversations.id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    existing = _tables()

    if "anchor_cases" not in existing:
        op.create_table(
            "anchor_cases",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("owner_type", sa.String(20), nullable=False, server_default="goal"),
            sa.Column("owner_id", sa.Integer(), nullable=False),
            sa.Column("anchor_mode", sa.String(30), nullable=False, server_default="evolving_system"),
            sa.Column("origin", sa.String(30), nullable=False, server_default="pedagogical_sandbox"),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("goal_summary", sa.Text(), nullable=True),
            sa.Column("current_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("version_label", sa.String(32), nullable=False, server_default="V1.0"),
            sa.Column("blueprint_json", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="active"),
            sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("user_id", "owner_type", "owner_id", name="uq_anchor_cases_owner_scope"),
            sa.CheckConstraint("owner_type IN ('goal', 'project', 'material')", name="ck_anchor_cases_owner_type"),
            sa.CheckConstraint(
                "anchor_mode IN ('evolving_system', 'problem_chain', 'recurring_scenario', 'framework_only')",
                name="ck_anchor_cases_mode",
            ),
            sa.CheckConstraint(
                "origin IN ('pedagogical_sandbox', 'user_real_project')",
                name="ck_anchor_cases_origin",
            ),
            sa.CheckConstraint("status IN ('active', 'paused', 'archived')", name="ck_anchor_cases_status"),
            sa.CheckConstraint("current_version >= 1", name="ck_anchor_cases_version"),
            sa.CheckConstraint("revision >= 1", name="ck_anchor_cases_revision"),
        )
        op.create_index("ix_anchor_cases_user_id", "anchor_cases", ["user_id"])
        op.create_index("ix_anchor_cases_owner_id", "anchor_cases", ["owner_id"])
        op.create_index("ix_anchor_cases_user_status", "anchor_cases", ["user_id", "status"])

    if "anchor_case_revisions" not in existing:
        op.create_table(
            "anchor_case_revisions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("case_id", sa.Integer(), sa.ForeignKey("anchor_cases.id", ondelete="CASCADE"), nullable=False),
            sa.Column("from_version", sa.Integer(), nullable=False),
            sa.Column("to_version", sa.Integer(), nullable=False),
            sa.Column("to_version_label", sa.String(32), nullable=False),
            sa.Column("change_kind", sa.String(24), nullable=False, server_default="evolve"),
            sa.Column("status", sa.String(20), nullable=False, server_default="confirmed"),
            sa.Column("trigger_problem", sa.Text(), nullable=True),
            sa.Column("changes_json", sa.JSON(), nullable=False),
            sa.Column("proposed_blueprint_json", sa.JSON(), nullable=True),
            sa.Column("user_summary", sa.Text(), nullable=True),
            sa.Column("source", sa.String(30), nullable=False, server_default="user"),
            sa.Column("idempotency_key", sa.String(120), nullable=True),
            sa.Column("linked_chapter_id", sa.Integer(), sa.ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True),
            sa.Column("linked_conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("confirmed_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "change_kind IN ('init', 'evolve', 'refactor', 'no_case_change', 'manual_edit')",
                name="ck_anchor_case_revisions_kind",
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'confirmed', 'discarded')",
                name="ck_anchor_case_revisions_status",
            ),
        )
        op.create_index("ix_anchor_case_revisions_user_id", "anchor_case_revisions", ["user_id"])
        op.create_index("ix_anchor_case_revisions_case_id", "anchor_case_revisions", ["case_id"])
        op.create_index("ix_anchor_case_revisions_case_status", "anchor_case_revisions", ["case_id", "status"])
        op.create_index(
            "uq_anchor_case_revisions_idempotency",
            "anchor_case_revisions",
            ["user_id", "case_id", "idempotency_key"],
            unique=True,
            sqlite_where=sa.text("idempotency_key IS NOT NULL"),
            postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        )

    if "coach_session_states" not in existing:
        op.create_table(
            "coach_session_states",
            sa.Column("user_id", sa.Integer(), primary_key=True),
            sa.Column("conversation_id", sa.Integer(), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("focus", sa.JSON(), nullable=False),
            sa.Column("observations", sa.JSON(), nullable=False),
            _owner_fk(),
        )
    if "coach_session_batches" not in existing:
        op.create_table(
            "coach_session_batches",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("conversation_id", sa.Integer(), nullable=False),
            sa.Column("user_message_id", sa.Integer(), nullable=False),
            sa.Column("turn_id", sa.String(36), nullable=False),
            sa.Column("call_id", sa.String(128), nullable=False),
            sa.Column("base_revision", sa.Integer(), nullable=False),
            sa.Column("operations", sa.JSON(), nullable=False),
            sa.Column("receipt", sa.JSON(), nullable=False),
            sa.Column("result", sa.JSON(none_as_null=True)),
            _owner_fk(),
            sa.ForeignKeyConstraint(
                ["conversation_id", "user_message_id"], ["chat_messages.conversation_id", "chat_messages.id"],
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("user_id", "conversation_id", "turn_id", "call_id", name="uq_coach_session_call"),
        )

    if "coach_lesson_wakeups" not in existing:
        op.create_table(
            "coach_lesson_wakeups",
            sa.Column("user_id", sa.Integer(), primary_key=True),
            sa.Column("conversation_id", sa.Integer(), primary_key=True),
            sa.Column("due_at", sa.DateTime(), nullable=False, index=True),
            _owner_fk(),
        )

    if "coach_settlement_proposals" not in existing:
        op.create_table(
            "coach_settlement_proposals",
            sa.Column("user_id", sa.Integer(), primary_key=True),
            sa.Column("conversation_id", sa.Integer(), primary_key=True),
            sa.Column("until_message_id", sa.Integer(), primary_key=True),
            sa.Column("revision", sa.Integer(), primary_key=True),
            sa.Column("trigger", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("source_hash", sa.String(64)),
            sa.Column("claim", sa.String(32)),
            sa.Column("available_at", sa.DateTime(), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("receipts", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            _owner_fk(),
        )
        op.create_index("ix_coach_settlement_due", "coach_settlement_proposals", ["trigger", "status", "available_at"])


def downgrade() -> None:
    existing = _tables()
    for table in (
        "coach_settlement_proposals",
        "coach_lesson_wakeups",
        "coach_session_batches",
        "coach_session_states",
        "anchor_case_revisions",
        "anchor_cases",
    ):
        if table in existing:
            op.drop_table(table)
