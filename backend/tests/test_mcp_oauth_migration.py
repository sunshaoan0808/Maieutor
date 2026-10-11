"""Revision 37 adds the OAuth tables without touching existing data, and can be rolled back."""
import sqlite3
from pathlib import Path

import pytest
from alembic import command

from app import database

PREVIOUS, CURRENT = "20260930_36", "20261004_37"
OAUTH_TABLES = {"oauth_grants", "oauth_tokens", "oauth_authorizations"}


def _config(path: Path):
    return database._alembic_config(f"sqlite+aiosqlite:///{path.as_posix()}")


def _execute(path: Path, sql: str, params: tuple = ()):
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        with connection:
            return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def _tables(path: Path) -> set[str]:
    return {row[0] for row in _execute(path, "SELECT name FROM sqlite_master WHERE type = 'table'")}


@pytest.fixture
def database_at_36(tmp_path: Path) -> Path:
    path = tmp_path / "revision37.db"
    command.upgrade(_config(path), PREVIOUS)
    _execute(path, "INSERT INTO users (id, username, email, hashed_password) VALUES (1, 'u', 'u@example.test', 'h')")
    return path


def _grant(path: Path, lifetime_days: int = 30):
    _execute(path, "INSERT INTO oauth_grants (user_id, client_id, client_name, scopes, resource, lifetime_days, "
                   "created_at, last_used_at) VALUES (1, 'c', 'C', 's', 'r', ?, '2026-10-04', '2026-10-04')", (lifetime_days,))


def test_upgrade_adds_the_tables_and_the_database_enforces_their_rules(database_at_36: Path):
    path = database_at_36
    command.upgrade(_config(path), CURRENT)
    assert OAUTH_TABLES <= _tables(path)
    assert _execute(path, "SELECT username FROM users") == [("u",)]

    with pytest.raises(sqlite3.IntegrityError):
        _grant(path, lifetime_days=0)
    _grant(path)
    token = ("INSERT INTO oauth_tokens (grant_id, kind, token_hash, scopes, created_at, expires_at) "
             "VALUES (1, ?, ?, 's', '2026-10-04', '2026-10-05')")
    _execute(path, token, ("access", "h1"))
    with pytest.raises(sqlite3.IntegrityError):
        _execute(path, token, ("access", "h1"))  # token hashes are unique
    with pytest.raises(sqlite3.IntegrityError):
        _execute(path, token, ("id_token", "h2"))

    _execute(path, "DELETE FROM users WHERE id = 1")  # deleting an account removes its connections and tokens
    assert _execute(path, "SELECT COUNT(*) FROM oauth_grants") == [(0,)]
    assert _execute(path, "SELECT COUNT(*) FROM oauth_tokens") == [(0,)]


def test_downgrade_removes_only_the_oauth_tables_and_upgrade_works_again(database_at_36: Path):
    path = database_at_36
    config = _config(path)
    command.upgrade(config, CURRENT)
    _grant(path)

    command.downgrade(config, PREVIOUS)
    assert not OAUTH_TABLES & _tables(path)
    assert {"users", "external_chat_sessions", "external_chat_settings"} <= _tables(path)

    command.upgrade(config, CURRENT)
    assert _execute(path, "SELECT COUNT(*) FROM oauth_grants") == [(0,)]
