"""知识图谱 API：路由匹配、参数校验、错误码与用户隔离（真实鉴权 + 独立 SQLite）。"""
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app


class ConceptGraphApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "graph_api.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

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

    async def _login(self, username: str) -> dict:
        register = await self.client.post(
            "/api/auth/register",
            json={"username": username, "email": f"{username}@example.com", "password": "graph-pass-123"},
        )
        self.assertEqual(register.status_code, 200, register.text)
        login = await self.client.post("/api/auth/login", data={"username": username, "password": "graph-pass-123"})
        self.assertEqual(login.status_code, 200, login.text)
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    async def _concept(self, headers: dict, name: str) -> int:
        response = await self.client.post("/api/concepts", json={"name": name}, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        return int(response.json()["id"])

    async def test_graph_routes_validate_and_scope_to_the_current_user(self):
        owner = await self._login("graph_api_owner")
        other = await self._login("graph_api_other")
        first = await self._concept(owner, "条件概率")
        second = await self._concept(owner, "贝叶斯定理")
        edge = await self.client.post(
            "/api/concepts/edges",
            json={"from_concept_id": first, "to_concept_id": second, "edge_type": "prerequisite_of"},
            headers=owner,
        )
        self.assertEqual(edge.status_code, 200, edge.text)

        # “/graph” 不能被 “/{concept_id}” 抢先匹配
        graph = await self.client.get("/api/concepts/graph", headers=owner)
        self.assertEqual(graph.status_code, 200, graph.text)
        body = graph.json()
        self.assertEqual({n["id"] for n in body["nodes"]}, {first, second})
        self.assertEqual(len(body["edges"]), 1)

        local = await self.client.get(
            "/api/concepts/graph", params={"focus_id": second, "depth": 2}, headers=owner,
        )
        self.assertEqual(local.status_code, 200, local.text)
        self.assertEqual(local.json()["focus_id"], second)

        self.assertEqual(
            (await self.client.get("/api/concepts/graph", params={"depth": 4}, headers=owner)).status_code, 422,
        )
        self.assertEqual(
            (await self.client.get("/api/concepts/graph", params={"focus_id": 999999}, headers=owner)).status_code,
            404,
        )
        self.assertEqual(
            (await self.client.get("/api/concepts/graph", params={"material_id": 999999}, headers=owner)).status_code,
            404,
        )
        # 其他用户既看不到这些概念，也不能拿它们做局部图中心
        self.assertEqual((await self.client.get("/api/concepts/graph", headers=other)).json()["nodes"], [])
        self.assertEqual(
            (await self.client.get("/api/concepts/graph", params={"focus_id": first}, headers=other)).status_code,
            404,
        )
        # 登录会写入 HttpOnly 会话 Cookie；清掉后才是真正的未登录请求
        self.client.cookies.clear()
        self.assertEqual((await self.client.get("/api/concepts/graph")).status_code, 401)


if __name__ == "__main__":
    unittest.main()
