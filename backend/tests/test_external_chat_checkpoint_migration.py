"""Revision 36 adds the memory-source setting and the checkpoint ledger without disturbing already-synced chats."""
import sqlite3
from pathlib import Path

import pytest
from alembic import command

from app import database

PREVIOUS, CURRENT = "20260930_35", "20260930_36"
CHECKPOINT_INSERT = (
    "INSERT INTO external_chat_checkpoints (user_id, external_session_row_id, fingerprint, covered_turns, result) "
    "VALUES (1, 1, 'f1', ?, '{}')"
)


def _config(path: Path):
    return database._alembic_config(f"sqlite+aiosqlite:///{path.as_posix()}")


def _execute(path: Path, sql: str, params: tuple = ()):
    connection = sqlite3.connect(path)
    try:
        with connection:
            return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def _tables(path: Path) -> set[str]:
    return {row[0] for row in _execute(path, "SELECT name FROM sqlite_master WHERE type = 'table'")}


def _columns(path: Path, table: str) -> set[str]:
    return {row[1] for row in _execute(path, f"PRAGMA table_info({table})")}


@pytest.fixture
def database_with_a_synced_chat(tmp_path: Path) -> Path:
    path = tmp_path / "revision36.db"
    command.upgrade(_config(path), PREVIOUS)
    _execute(path, "INSERT INTO users (id, username, email, hashed_password) VALUES (1, 'u', 'u@example.test', 'h')")
    _execute(path, "INSERT INTO chat_conversations (id, user_id, title) VALUES (1, 1, 'synced chat')")
    _execute(
        path,
        "INSERT INTO external_chat_sessions (id, user_id, provider, external_session_id, conversation_id) "
        "VALUES (1, 1, 'chatgpt', 'chat-1', 1)",
    )
    return path


def test_upgrade_keeps_synced_chats_and_gives_nobody_a_settings_row(database_with_a_synced_chat: Path):
    path = database_with_a_synced_chat
    assert "external_chat_settings" not in _tables(path)

    command.upgrade(_config(path), CURRENT)

    assert {"external_chat_settings", "external_chat_checkpoints"} <= _tables(path)
    assert _execute(path, "SELECT external_session_id, status, checkpointed_turns FROM external_chat_sessions") == [
        ("chat-1", "active", 0),
    ]
    # No row means the default (internal memory), so existing users are never switched to ChatGPT-side memory.
    assert _execute(path, "SELECT COUNT(*) FROM external_chat_settings") == [(0,)]


def test_the_database_itself_rejects_an_unknown_memory_source_and_a_bad_checkpoint(database_with_a_synced_chat: Path):
    path = database_with_a_synced_chat
    command.upgrade(_config(path), CURRENT)

    _execute(path, "INSERT INTO external_chat_settings (user_id, memory_source) VALUES (1, 'mcp')")
    with pytest.raises(sqlite3.IntegrityError):
        _execute(path, "UPDATE external_chat_settings SET memory_source = 'both' WHERE user_id = 1")

    with pytest.raises(sqlite3.IntegrityError):
        _execute(path, CHECKPOINT_INSERT, (0,))
    _execute(path, CHECKPOINT_INSERT, (3,))
    with pytest.raises(sqlite3.IntegrityError):
        _execute(path, CHECKPOINT_INSERT, (3,))


def test_downgrade_removes_only_what_revision_36_added_and_it_can_be_applied_again(database_with_a_synced_chat: Path):
    path = database_with_a_synced_chat
    config = _config(path)
    command.upgrade(config, CURRENT)
    _execute(path, "UPDATE external_chat_sessions SET checkpointed_turns = 4 WHERE id = 1")

    command.downgrade(config, PREVIOUS)

    assert not {"external_chat_settings", "external_chat_checkpoints"} & _tables(path)
    assert "checkpointed_turns" not in _columns(path, "external_chat_sessions")
    assert _execute(path, "SELECT external_session_id, conversation_id, status FROM external_chat_sessions") == [
        ("chat-1", 1, "active"),
    ]

    command.upgrade(config, CURRENT)
    assert _execute(path, "SELECT checkpointed_turns FROM external_chat_sessions") == [(0,)]
