"""Persist authorized server-visible Vault schedules."""
from alembic import op
import sqlalchemy as sa

revision = "20261118_77"
down_revision = "20261118_76"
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
    op.create_table(
        "obsidian_sync_schedules",
        sa.Column("connection_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vault_ref", sa.String(512), nullable=False),
        sa.Column("interval_minutes", sa.Integer, nullable=False, server_default=sa.text("60")),
        sa.Column("next_run_at", sa.DateTime, nullable=False),
        sa.Column("last_attempt_at", sa.DateTime),
        sa.Column("last_success_at", sa.DateTime),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_until", sa.DateTime),
        sa.Column("last_summary", sa.JSON(none_as_null=True)),
        sa.Column("last_error_code", sa.String(24)),
        sa.ForeignKeyConstraint(
            ["user_id", "connection_id"], ["connector_connections.user_id", "connector_connections.id"],
            name="fk_obsidian_schedule_owner_connection", ondelete="CASCADE",
        ),
        sa.CheckConstraint("interval_minutes IN (30, 60)", name="ck_obsidian_schedule_interval"),
        sa.CheckConstraint(
            "(lease_token IS NULL AND lease_until IS NULL) OR (lease_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="ck_obsidian_schedule_lease",
        ),
        sa.CheckConstraint(
            "last_error_code IN ('vault_unavailable', 'partial_scan', 'sync_failed')",
            name="ck_obsidian_schedule_error",
        ),
    )
    op.create_index("ix_obsidian_schedule_due", "obsidian_sync_schedules", ["next_run_at", "connection_id"])
    op.create_index("ix_obsidian_schedule_owner", "obsidian_sync_schedules", ["user_id"])


def downgrade():
    _begin_sqlite_ddl_transaction()
    op.drop_table("obsidian_sync_schedules")
