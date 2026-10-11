"""Memory concurrency checks against an explicitly selected disposable PostgreSQL."""
import asyncio
import os
import unittest
import uuid
from contextlib import asynccontextmanager
from unittest.mock import patch

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.memory import MemoryDeclaration, UserMemory
from app.models.user import User
from app.services.agent_long_memory_service import upsert_agent_memory
from app.services.agent_memory_learning_service import run_agent_memory_learning_if_due
from app.services.learning_event_service import record_learning_event

URL = os.environ.get("MNEMOX_MEMORY_TEST_POSTGRES_URL", "")


@unittest.skipUnless(URL, "MNEMOX_MEMORY_TEST_POSTGRES_URL requires a disposable database")
class AgentMemoryPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if url.host not in {"127.0.0.1", "localhost", "::1"} or not (url.database or "").startswith("mnemox_memory_test"):
            raise RuntimeError("Memory tests only allow a loopback mnemox_memory_test database")
        self.schema = "memory_test_" + uuid.uuid4().hex
        self.admin = create_async_engine(URL)
        async with self.admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = self._engine(pool_size=1)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as session:
            user = User(username="memory_owner", email="memory_owner@example.com", hashed_password="hash", is_active=True)
            session.add(user)
            await session.flush()
            self.user_id = int(user.id)
            await record_learning_event(session, self.user_id, "pomodoro.completed", source="test", duration=1500)
            await session.commit()

    def _engine(self, *, pool_size):
        return create_async_engine(URL, pool_size=pool_size, max_overflow=0, pool_timeout=2,
            connect_args={"server_settings": {"search_path": self.schema, "lock_timeout": "3000", "statement_timeout": "5000"}})

    async def asyncTearDown(self):
        await self.engine.dispose()
        async with self.admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.admin.dispose()

    async def test_scheduled_learning_needs_only_one_connection_and_releases_lock(self):
        async with self.sessions() as caller:
            result = await asyncio.wait_for(run_agent_memory_learning_if_due(caller, self.user_id), timeout=5)
            self.assertEqual(result["processed_event_count"], 1)
            self.assertIsNone(await run_agent_memory_learning_if_due(caller, self.user_id))
        async with self.engine.connect() as connection:
            count = await connection.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()"))
            self.assertEqual(count, 0)

    async def test_database_lock_serializes_workers_without_process_local_lock(self):
        await self.engine.dispose()
        self.engine = self._engine(pool_size=2)
        sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        @asynccontextmanager
        async def independent_process_lock(*args):
            yield

        async def invoke():
            async with sessions() as session:
                return await run_agent_memory_learning_if_due(session, self.user_id)

        with patch("app.services.agent_memory_learning_service._local_lock", independent_process_lock):
            results = await asyncio.wait_for(asyncio.gather(invoke(), invoke()), timeout=10)
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(sum(result is None for result in results), 1)

    async def test_concurrent_equal_facts_keep_one_confirmed_declaration(self):
        await self.engine.dispose()
        self.engine = self._engine(pool_size=4)
        sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async def invoke(index):
            async with sessions() as session:
                row = await upsert_agent_memory(session, self.user_id, memory_key="same_fact",
                    memory_value="prefers short examples", source_type="test", source_id=f"source:{index}")
                await session.commit()
                return int(row.id)

        ids = await asyncio.wait_for(asyncio.gather(*(invoke(index) for index in range(4))), timeout=10)
        self.assertEqual(len(set(ids)), 1)
        async with sessions() as session:
            declarations = (await session.scalars(select(MemoryDeclaration).where(
                MemoryDeclaration.fact_key == "same_fact", MemoryDeclaration.review_status == "confirmed",
                MemoryDeclaration.valid_to.is_(None)))).all()
            projections = (await session.scalars(select(UserMemory).where(
                UserMemory.memory_key == "same_fact", UserMemory.status == "active",
                UserMemory.review_status == "confirmed"))).all()
        self.assertEqual(len(declarations), 1)
        self.assertEqual(len(projections), 1)
