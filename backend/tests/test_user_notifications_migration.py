"""Revision 38 adds the bell's notification table without touching existing data, and can be rolled back."""
import sqlite3
from pathlib import Path

import pytest
from alembic import command

from app import database

PREVIOUS, CURRENT = "20261004_37", "20261007_38"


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


def _notify(path: Path, key: str, priority: str = "normal"):
    _execute(path, "INSERT INTO user_notifications (user_id, kind, priority, title, body, dedupe_key, created_at) "
                   "VALUES (1, 'progress', ?, 't', '', ?, '2026-10-07')", (priority, key))


@pytest.fixture
def database_at_37(tmp_path: Path) -> Path:
    path = tmp_path / "revision38.db"
    command.upgrade(_config(path), PREVIOUS)
    _execute(path, "INSERT INTO users (id, username, email, hashed_password) VALUES (1, 'u', 'u@example.test', 'h')")
    return path


def test_upgrade_adds_the_table_and_the_database_enforces_its_rules(database_at_37: Path):
    path = database_at_37
    command.upgrade(_config(path), CURRENT)
    assert "user_notifications" in _tables(path)
    assert _execute(path, "SELECT username FROM users") == [("u",)]

    _notify(path, "a")
    with pytest.raises(sqlite3.IntegrityError):
        _notify(path, "a")  # one row per user and dedupe key
    with pytest.raises(sqlite3.IntegrityError):
        _notify(path, "b", priority="urgent")
    _execute(path, "DELETE FROM users WHERE id = 1")  # deleting an account removes its notifications
    assert _execute(path, "SELECT COUNT(*) FROM user_notifications") == [(0,)]


def test_downgrade_removes_only_the_notification_table_and_upgrade_works_again(database_at_37: Path):
    path = database_at_37
    config = _config(path)
    command.upgrade(config, CURRENT)
    _notify(path, "a")

    command.downgrade(config, PREVIOUS)
    assert "user_notifications" not in _tables(path)
    assert {"users", "oauth_grants", "external_chat_sessions"} <= _tables(path)

    command.upgrade(config, CURRENT)
    assert _execute(path, "SELECT COUNT(*) FROM user_notifications") == [(0,)]
