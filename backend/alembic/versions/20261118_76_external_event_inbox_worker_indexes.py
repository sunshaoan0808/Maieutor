"""Index inbox claims and the account-wide receipt quota.

Revision ID: 20261118_76
Revises: 20261117_75
"""
from alembic import op

revision = "20261118_76"
down_revision = "20261117_75"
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
    op.create_index(
        "ix_external_event_inbox_due", "external_event_inbox",
        ["status", "next_retry_at", "lease_expires_at", "received_at", "id"],
    )
    op.create_index(
        "ix_external_event_inbox_owner_received", "external_event_inbox", ["user_id", "received_at"],
    )


def downgrade():
    _begin_sqlite_ddl_transaction()
    op.drop_index("ix_external_event_inbox_owner_received", table_name="external_event_inbox")
    op.drop_index("ix_external_event_inbox_due", table_name="external_event_inbox")
