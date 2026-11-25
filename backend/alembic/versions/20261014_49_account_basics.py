"""U1: case-insensitive usernames, administrators, invites and reset audit.

Revision ID: 20261014_49
Revises: 20261013_48
"""
from alembic import op, context
import sqlalchemy as sa

revision = "20261014_49"
down_revision = "20261013_48"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("U1 requires an online migration connection for Unicode username normalization and conflict checks; offline SQL generation must stop at 20261013_48")
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, username, email FROM users ORDER BY id")).mappings().all()
    keys = {}
    emails = {}
    conflicts = []
    for row in rows:
        user_id = int(row["id"])
        key = str(row["username"]).strip().casefold()
        email = str(row["email"]).strip().lower()
        if len(key) > 50:
            conflicts.append(f"username_key too long: {user_id}")
        if key in keys:
            conflicts.append(f"username_key: {keys[key]}, {user_id}")
        if email in emails:
            conflicts.append(f"email: {emails[email]}, {user_id}")
        keys[key] = user_id
        emails[email] = user_id
    if conflicts:
        raise RuntimeError("U1 migration has conflicting user IDs; resolve manually: " + "; ".join(conflicts))
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.create_table(
        "invite_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("code_hint", sa.String(4), nullable=False),
        sa.Column("note", sa.String(100), nullable=False, server_default=""),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime()),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_table(
        "account_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("target_email", sa.String(200)),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("request_ip", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_account_tokens_user_id", "account_tokens", ["user_id"])
    op.create_table(
        "account_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("target_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("ip", sa.String(64)),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    # A default permits ALTER TABLE ADD COLUMN on SQLite without rebuilding an
    # FK-heavy users table. The ORM always supplies a computed username key.
    op.add_column("users", sa.Column("username_key", sa.String(50), nullable=False, server_default=""))
    op.add_column("users", sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime()))
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime()))
    if op.get_bind().dialect.name == "sqlite":
        # SQLite accepts REFERENCES on ADD COLUMN, while Alembic otherwise
        # attempts the unsupported separate ADD CONSTRAINT operation.
        op.execute("ALTER TABLE users ADD COLUMN invite_code_id INTEGER REFERENCES invite_codes(id) ON DELETE SET NULL")
    else:
        op.add_column("users", sa.Column("invite_code_id", sa.Integer(),
                    sa.ForeignKey("invite_codes.id", ondelete="SET NULL")))

    for row in rows:
        conn.execute(sa.text("UPDATE users SET username_key=:k, email=:e WHERE id=:id"),
                     {"k":str(row["username"]).strip().casefold(),
                      "e":str(row["email"]).strip().lower(),"id":int(row["id"])})
    op.create_index("ix_users_username_key", "users", ["username_key"], unique=True)
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)
    conn.execute(sa.text("INSERT INTO system_settings (key,value) VALUES ('account_bootstrap_lock','locked')"))


def downgrade():
    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_index("ix_users_username_key", table_name="users")
    columns = ("invite_code_id", "password_changed_at", "last_login_at", "is_admin", "username_key")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("users", naming_convention={
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
        }) as batch:
            batch.drop_constraint("fk_users_invite_code_id_invite_codes", type_="foreignkey")
            for name in columns:
                batch.drop_column(name)
    else:
        for name in columns:
            op.drop_column("users", name)
    op.drop_table("account_events")
    op.drop_index("ix_account_tokens_user_id", table_name="account_tokens")
    op.drop_table("account_tokens")
    op.drop_table("invite_codes")
    op.drop_table("system_settings")
