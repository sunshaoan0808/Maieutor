"""Add external source connections and their account-owned event inbox.

Revision ID: 20261117_75
Revises: 20261117_74
"""
import sqlalchemy as sa
from alembic import op

revision = "20261117_75"
down_revision = "20261117_74"
branch_labels = None
depends_on = None


def _begin_sqlite_ddl_transaction():
    # SQLite's legacy driver may leave DDL outside Alembic's transaction
    # until the first DML statement. Begin before DDL so the schema and
    # Alembic version can be committed or rolled back together.
    context = op.get_context()
    if context.dialect.name == "sqlite" and not context.as_sql:
        bind = op.get_bind()
        if not bind.connection.driver_connection.in_transaction:
            bind.exec_driver_sql("BEGIN")


def upgrade():
    _begin_sqlite_ddl_transaction()
    op.create_table(
        "connector_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_type", sa.String(32), nullable=False),
        sa.Column("source_identity_hash", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("allowed_capabilities", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("consent_revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_at", sa.DateTime()),
        sa.UniqueConstraint("user_id", "id", name="uq_connector_connection_owner_id"),
        sa.UniqueConstraint(
            "user_id", "provider_type", "source_identity_hash",
            name="uq_connector_connection_user_source",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'revoked', 'expired')",
            name="ck_connector_connection_status",
        ),
        sa.CheckConstraint("consent_revision >= 1", name="ck_connector_connection_consent"),
    )

    op.create_table(
        "external_event_inbox",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connection_id", sa.String(36), nullable=False),
        # Let CHECK see the whole identifier, including trailing spaces, on PostgreSQL.
        sa.Column("external_event_id", sa.String(256).with_variant(sa.String(), "postgresql"), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("event_kind", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("safe_payload", sa.JSON()),
        sa.Column("payload_ref", sa.String(512)),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime()),
        sa.Column("status", sa.String(16), nullable=False, server_default="accepted"),
        sa.Column("lease_token", sa.String(64)),
        sa.Column("lease_expires_at", sa.DateTime()),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_retry_at", sa.DateTime()),
        sa.Column("last_error_code", sa.String(64)),
        sa.ForeignKeyConstraint(
            ["user_id", "connection_id"], ["connector_connections.user_id", "connector_connections.id"],
            name="fk_external_event_inbox_owner_connection",
        ),
        sa.UniqueConstraint(
            "user_id", "connection_id", "external_event_id", name="uq_external_event_inbox_identity",
        ),
        sa.CheckConstraint(
            "status IN ('accepted', 'processing', 'processed', 'failed', 'quarantined', 'revoked')",
            name="ck_external_event_inbox_status",
        ),
        sa.CheckConstraint("schema_version >= 1", name="ck_external_event_inbox_schema_version"),
        sa.CheckConstraint("retry_count >= 0", name="ck_external_event_inbox_retry_count"),
        sa.CheckConstraint(
            "length(external_event_id) BETWEEN 1 AND 256", name="ck_external_event_inbox_event_id_length",
        ),
        sa.CheckConstraint(
            "typeof(external_event_id) = 'text' AND instr(external_event_id, char(0)) = 0",
            name="ck_external_event_inbox_sqlite_text_id",
        ).ddl_if(dialect="sqlite"),
    )
    op.create_index(
        "ix_external_event_inbox_owner_connection_received", "external_event_inbox",
        ["user_id", "connection_id", "received_at"],
    )


def downgrade():
    # This removes the receipts and connections. Use only for disposable or empty tables.
    _begin_sqlite_ddl_transaction()
    op.drop_table("external_event_inbox")
    op.drop_table("connector_connections")
