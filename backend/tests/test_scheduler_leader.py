"""单一调度领导者选举（PostgreSQL advisory lock）单元与集成测试。"""

import os

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.services.scheduler_leader import (
    SCHEDULER_LEADER_LOCK_KEY,
    acquire_scheduler_leader,
    release_scheduler_leader,
)

PG_URL_ENV = "MNEMOX_SCHEDULER_LEADER_PG_URL"


class _FakeDialect:
    def __init__(self, name):
        self.name = name


class _FakePGConn:
    def __init__(self, acquired):
        self.acquired = acquired
        self.closed = False
        self.invalidated = False
        self.scalar_calls = []

    async def scalar(self, stmt, params=None):
        self.scalar_calls.append((str(stmt), params))
        return self.acquired

    async def close(self):
        self.closed = True

    async def invalidate(self):
        self.invalidated = True
        self.closed = True


class _FakeEngine:
    def __init__(self, conn, dialect="postgresql"):
        self.conn = conn
        self.dialect = _FakeDialect(dialect)
        self.connect_calls = 0

    async def connect(self):
        self.connect_calls += 1
        return self.conn


class _BrokenEngine:
    dialect = _FakeDialect("postgresql")

    async def connect(self):
        raise RuntimeError("db down")


def test_lock_key_is_stable():
    # 跨进程互斥依赖固定键；改动会导致滚动发布期间两个进程同时调度。
    assert SCHEDULER_LEADER_LOCK_KEY == 0x4D414535


@pytest.mark.asyncio
async def test_sqlite_has_no_leader_lock(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'leader.db'}")
    try:
        is_leader, lock = await acquire_scheduler_leader(engine)
    finally:
        await engine.dispose()
    assert is_leader is True
    assert lock is None


@pytest.mark.asyncio
async def test_postgres_second_process_is_not_leader():
    conn = _FakePGConn(acquired=False)
    engine = _FakeEngine(conn)
    is_leader, lock = await acquire_scheduler_leader(engine)
    assert is_leader is False
    assert lock is None
    assert conn.closed is True
    stmt, params = conn.scalar_calls[0]
    assert "pg_try_advisory_lock" in stmt
    assert params == {"key": SCHEDULER_LEADER_LOCK_KEY}


@pytest.mark.asyncio
async def test_postgres_leader_keeps_lock_connection_open():
    conn = _FakePGConn(acquired=True)
    engine = _FakeEngine(conn)
    is_leader, lock = await acquire_scheduler_leader(engine)
    assert is_leader is True
    assert lock is not None
    assert lock.connection is conn
    assert conn.closed is False
    await release_scheduler_leader(lock)
    assert conn.closed is True and conn.invalidated is True
    # 空句柄释放保持幂等，不抛异常
    await release_scheduler_leader(None)


@pytest.mark.asyncio
async def test_election_can_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULER_LEADER_ELECTION", False)
    engine = _FakeEngine(_FakePGConn(acquired=False))
    is_leader, lock = await acquire_scheduler_leader(engine)
    assert (is_leader, lock) == (True, None)
    assert engine.connect_calls == 0


@pytest.mark.asyncio
async def test_lock_error_fails_open():
    is_leader, lock = await acquire_scheduler_leader(_BrokenEngine())
    assert (is_leader, lock) == (True, None)


@pytest.mark.asyncio
async def test_postgres_advisory_lock_is_exclusive_and_released():
    url = os.environ.get(PG_URL_ENV)
    if not url:
        pytest.skip(f"Set {PG_URL_ENV} to run against a disposable PostgreSQL instance")
    # 与生产一致：锁连接必须走 NullPool，否则 close() 只是把持锁的物理连接
    # 还回池子，锁不会释放。
    first_engine = create_async_engine(url, poolclass=NullPool)
    second_engine = create_async_engine(url, poolclass=NullPool)
    try:
        first_leader, first_lock = await acquire_scheduler_leader(first_engine)
        assert first_leader is True and first_lock is not None

        second_leader, second_lock = await acquire_scheduler_leader(second_engine)
        assert second_leader is False and second_lock is None

        await release_scheduler_leader(first_lock)
        third_leader, third_lock = await acquire_scheduler_leader(second_engine)
        assert third_leader is True and third_lock is not None
        await release_scheduler_leader(third_lock)
    finally:
        await first_engine.dispose()
        await second_engine.dispose()
