"""Repair SQLite owner FK actions lost by historical inline-column reflection.

Revision ID: 20261021_60
Revises: 20261015_59
"""
from alembic import op
import sqlalchemy as sa

revision = "20261021_60"
down_revision = "20261015_59"
branch_labels = None
depends_on = None

NAMING = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}

def upgrade():
    connection = op.get_bind()
    if connection.dialect.name != "sqlite":
        return
    for table, column, target, action in (
        ("output_evaluations", "user_id", "users", "CASCADE"),
        ("users", "invite_code_id", "invite_codes", "SET NULL"),
    ):
        foreign_key = next(fk for fk in sa.inspect(connection).get_foreign_keys(table)
                           if fk["constrained_columns"] == [column])
        if foreign_key.get("options", {}).get("ondelete") == action:
            continue
        name = foreign_key["name"] or f"fk_{table}_{column}_{target}"
        # SQLite reflection cannot copy expression indexes; restore explicitly.
        if table == "users":
            op.drop_index("uq_users_email_lower", table_name="users")
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            batch.drop_constraint(name, type_="foreignkey")
            batch.create_foreign_key(name, target, [column], ["id"], ondelete=action)
        if table == "users":
            op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)

def downgrade():
    # Keep the corrected actions: reverting would reintroduce orphaned feedback.
    pass
