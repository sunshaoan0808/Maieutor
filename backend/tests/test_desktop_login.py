"""端侧登录交接：一次性码签发、单次兑换、过期与设备校验。"""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.auth_desktop_code import AuthDesktopCode
from app.models.user import User
from app.utils.utc import utc_now_db


class DesktopLoginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        path = Path(self.temp.name)
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{path}/db.sqlite", connect_args={"timeout": 25}
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.sessions

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        async with self.sessions.begin() as db:
            user = User(
                username="Desktop_Owner", email="desktop@example.com", hashed_password="hash"
            )
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    def auth(self) -> dict[str, str]:
        token = create_access_token({"sub": str(self.user_id), "token_version": 0})
        return {"Authorization": "Bearer " + token}

    async def issue_code(self, device_id: str | None = "device-1") -> str:
        response = await self.client.post(
            "/api/auth/desktop/code", headers=self.auth(), json={"device_id": device_id}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["code"]

    async def test_code_requires_login_and_returns_single_plaintext(self):
        anonymous = await self.client.post(
            "/api/auth/desktop/code", json={"device_id": "device-1"}
        )
        self.assertEqual(anonymous.status_code, 401)

        response = await self.client.post(
            "/api/auth/desktop/code", headers=self.auth(), json={"device_id": "device-1"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["code"])
        self.assertEqual(payload["expires_in"], 60)
        self.assertEqual(
            payload["deep_link"], f"maieutor-thin://signin?code={payload['code']}"
        )
        async with self.sessions() as db:
            row = await db.scalar(select(AuthDesktopCode).where(
                AuthDesktopCode.code_hash
                == hashlib.sha256(payload["code"].encode()).hexdigest()
            ))
            self.assertIsNotNone(row)
            self.assertNotEqual(row.code_hash, payload["code"])
            self.assertIsNone(row.consumed_at)

    async def test_exchange_sets_token_and_cookie(self):
        code = await self.issue_code("device-1")
        response = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": code, "device_id": "device-1"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["access_token"])
        self.assertEqual(payload["token_type"], "bearer")
        self.assertIn("mnemox_access_token=", response.headers.get("set-cookie", ""))

    async def test_exchange_rejects_reuse_expiry_and_device_mismatch(self):
        code = await self.issue_code("device-1")
        first = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": code, "device_id": "device-1"}
        )
        self.assertEqual(first.status_code, 200, first.text)
        reused = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": code, "device_id": "device-1"}
        )
        self.assertEqual(reused.status_code, 401)
        self.assertEqual(reused.json()["detail"], "登录码无效或已过期")

        expired_code = await self.issue_code("device-expired")
        async with self.sessions.begin() as db:
            row = await db.scalar(select(AuthDesktopCode).where(
                AuthDesktopCode.code_hash
                == hashlib.sha256(expired_code.encode()).hexdigest()
            ))
            row.expires_at = utc_now_db() - timedelta(seconds=1)
        expired = await self.client.post(
            "/api/auth/desktop/exchange",
            json={"code": expired_code, "device_id": "device-expired"},
        )
        self.assertEqual(expired.status_code, 401)

        bound_code = await self.issue_code("device-a")
        mismatch = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": bound_code, "device_id": "device-b"}
        )
        self.assertEqual(mismatch.status_code, 401)
        matched = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": bound_code, "device_id": "device-a"}
        )
        self.assertEqual(matched.status_code, 200, matched.text)

    async def test_issuing_new_code_invalidates_previous_one_for_same_device(self):
        older = await self.issue_code("device-same")
        newer = await self.issue_code("device-same")
        stale = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": older, "device_id": "device-same"}
        )
        self.assertEqual(stale.status_code, 401)
        fresh = await self.client.post(
            "/api/auth/desktop/exchange", json={"code": newer, "device_id": "device-same"}
        )
        self.assertEqual(fresh.status_code, 200, fresh.text)


if __name__ == "__main__":
    unittest.main()
