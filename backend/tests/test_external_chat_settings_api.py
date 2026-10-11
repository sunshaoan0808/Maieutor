"""GET/PUT /api/external-chat/settings: the per-user choice of who distils memory for synced ChatGPT chats.

Goes through the real FastAPI app over an in-memory ASGI transport; only the database is swapped for a temp SQLite file.
"""
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app
from app.services.external_chat_service import get_sync_state

URL = "/api/external-chat/settings"


class ExternalChatSettingsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "settings.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        sessionmaker = self.sessionmaker

        async def _override_get_db():
            async with sessionmaker() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = _override_get_db
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def login(self, name):
        credentials = {"username": name, "password": "Settings-Pass-123"}
        register = await self.client.post("/api/auth/register", json={**credentials, "email": f"{name}@example.com"})
        self.assertEqual(register.status_code, 200, register.text)
        login = await self.client.post("/api/auth/login", data=credentials)
        self.assertEqual(login.status_code, 200, login.text)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        me = await self.client.get("/api/auth/me", headers=headers)
        return headers, me.json()["id"]

    async def announced_to_chatgpt(self, user_id):
        """What the MCP tools tell ChatGPT about this user's memory mode."""
        async with self.sessionmaker() as db:
            return (await get_sync_state(db, user_id=user_id, external_session_id="any-chat"))["memory_source"]

    async def test_every_route_requires_a_login(self):
        self.assertEqual((await self.client.get(URL)).status_code, 401)
        self.assertEqual((await self.client.put(URL, json={"memory_source": "mcp"})).status_code, 401)

    async def test_new_accounts_start_on_internal_memory_and_can_switch_both_ways(self):
        headers, user_id = await self.login("alice")
        first = await self.client.get(URL, headers=headers)
        self.assertEqual((first.status_code, first.json()), (200, {"memory_source": "internal"}))
        self.assertEqual(await self.announced_to_chatgpt(user_id), "internal")

        switched = await self.client.put(URL, headers=headers, json={"memory_source": "mcp"})
        self.assertEqual((switched.status_code, switched.json()), (200, {"memory_source": "mcp"}))
        self.assertEqual((await self.client.get(URL, headers=headers)).json(), {"memory_source": "mcp"})
        self.assertEqual(await self.announced_to_chatgpt(user_id), "mcp")

        back = await self.client.put(URL, headers=headers, json={"memory_source": "internal"})
        self.assertEqual(back.json(), {"memory_source": "internal"})
        self.assertEqual(await self.announced_to_chatgpt(user_id), "internal")

    async def test_bad_bodies_are_rejected_and_change_nothing(self):
        headers, _ = await self.login("alice")
        await self.client.put(URL, headers=headers, json={"memory_source": "mcp"})
        for body in (
            {"memory_source": "both"}, {"memory_source": ""}, {"memory_source": None}, {"memory_source": ["mcp"]},
            {}, {"memory_source": "internal", "user_id": 2},
        ):
            with self.subTest(body=body):
                self.assertEqual((await self.client.put(URL, headers=headers, json=body)).status_code, 422)
        self.assertEqual((await self.client.get(URL, headers=headers)).json(), {"memory_source": "mcp"})

    async def test_one_users_choice_never_reaches_another_user(self):
        alice, alice_id = await self.login("alice")
        bob, bob_id = await self.login("bob")
        await self.client.put(URL, headers=alice, json={"memory_source": "mcp"})

        self.assertEqual((await self.client.get(URL, headers=bob)).json(), {"memory_source": "internal"})
        self.assertEqual(await self.announced_to_chatgpt(bob_id), "internal")
        refused = await self.client.put(URL, headers=bob, json={"memory_source": "internal", "user_id": alice_id})
        self.assertEqual(refused.status_code, 422)
        await self.client.put(URL, headers=bob, json={"memory_source": "internal"})

        self.assertEqual((await self.client.get(URL, headers=alice)).json(), {"memory_source": "mcp"})
        self.assertEqual(await self.announced_to_chatgpt(alice_id), "mcp")


if __name__ == "__main__":
    unittest.main()
