"""B/I: signed-user throttling and device-scoped session revocation."""
import unittest
import tempfile
from pathlib import Path
from secrets import token_urlsafe
from datetime import datetime, timedelta
from unittest.mock import patch

import httpx
import jwt
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.responses import JSONResponse

from app.config import settings
from app.database import Base, get_db
from app.main import app as api_app
from app.middleware.security import RateLimitMiddleware
import app.models


class RateLimitBehaviorTests(unittest.IsolatedAsyncioTestCase):
    async def test_signed_identity_gets_user_budget_and_me_is_not_login_bucketing(self):
        mini = FastAPI()
        mini.add_middleware(RateLimitMiddleware)

        @mini.get("/api/auth/me")
        async def me():
            return {"ok": True}

        @mini.get("/api/items")
        async def items():
            return {"ok": True}

        @mini.post("/api/auth/login")
        async def login():
            return {"ok": True}

        token = jwt.encode({
            "sub": "42", "exp": datetime.utcnow() + timedelta(hours=1), "tv": 0,
        }, settings.SECRET_KEY, algorithm="HS256")
        with (
            patch.object(settings, "RATE_LIMIT_ENABLED", True),
            patch.object(settings, "RATE_LIMIT_PER_MINUTE", 1),
            patch.object(settings, "USER_RATE_LIMIT_PER_MINUTE", 3),
            patch.object(settings, "AUTH_RATE_LIMIT_PER_MINUTE", 1),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mini), base_url="http://test") as client:
                client.cookies.set(settings.AUTH_COOKIE_NAME, token)
                first = await client.get("/api/auth/me")
                second = await client.get("/api/auth/me")
                third = await client.get("/api/items")
                fourth = await client.get("/api/items")
                login_first = await client.post("/api/auth/login")
                login_second = await client.post("/api/auth/login")
        self.assertEqual([first.status_code, second.status_code, third.status_code,
                          fourth.status_code, login_first.status_code, login_second.status_code],
                         [200, 200, 200, 429, 200, 429])
        self.assertIn("retry-after", fourth.headers)

    async def test_header_user_id_cannot_unlock_user_bucket(self):
        mini = FastAPI()
        mini.add_middleware(RateLimitMiddleware)

        @mini.get("/api/items")
        async def items():
            return JSONResponse({"ok": True})

        with (patch.object(settings, "RATE_LIMIT_ENABLED", True),
              patch.object(settings, "RATE_LIMIT_PER_MINUTE", 1),
              patch.object(settings, "USER_RATE_LIMIT_PER_MINUTE", 100)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mini), base_url="http://test") as client:
                first = await client.get("/api/items", headers={"X-Mnemox-User-Id": "999"})
                second = await client.get("/api/items", headers={"X-Mnemox-User-Id": "888"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)


class PublicConfigTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmpdir.name) / 'public.sqlite3'}"
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        sessions = self.sessionmaker

        async def override_db():
            async with sessions() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        api_app.dependency_overrides[get_db] = override_db

    async def asyncTearDown(self):
        api_app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def test_mit_source_link_is_public_and_can_be_disabled(self):
        with patch.object(settings, "REGISTRATION_MODE", "open"):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app),
                                         base_url="http://test") as client:
                with patch.object(settings, "SOURCE_CODE_URL", "https://github.com/wlohf/Maieutor"):
                    shown = await client.get("/api/system/public-config")
                with patch.object(settings, "SOURCE_CODE_URL", ""):
                    hidden = await client.get("/api/system/public-config")
            self.assertEqual(shown.status_code, 200, shown.text)
            self.assertEqual(shown.json(), {
                "app_name": "启问",
                "source_code_url": "https://github.com/wlohf/Maieutor",
                "license": "MIT",
                "ai_setup_guide_url": "",
                "ai_setup_guide_name": "",
                "ai_setup_guide_base_url": "",
                "community_group_text": "",
                "mcp_public_url": "",
                "registration_mode": "open",
                "email_enabled": False,
                "email_reset_minutes": 30,
                "first_user": True,
            })
            self.assertEqual(hidden.status_code, 200, hidden.text)
            self.assertEqual(hidden.json()["source_code_url"], "")
            with patch.object(settings, "AI_SETUP_GUIDE_URL", "https://example.com/guide"), \
                 patch.object(settings, "AI_SETUP_GUIDE_NAME", "示例供应商"):
                from app.routers.system import public_config
                async with self.sessionmaker() as db:
                    public = await public_config(db=db)
            self.assertEqual(public.ai_setup_guide_url, "https://example.com/guide")
            self.assertEqual(public.ai_setup_guide_name, "示例供应商")


class LogoutScopeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        api_app.dependency_overrides[get_db] = override
        self.one = httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app), base_url="http://test")
        self.two = httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app), base_url="http://test")

    async def asyncTearDown(self):
        await self.one.aclose()
        await self.two.aclose()
        api_app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()

    async def test_legacy_token_without_jti_logs_out_and_clears_cookie(self):
        password = token_urlsafe(24)
        reg = await self.one.post("/api/auth/register", json={
            "username": "legacy", "email": "legacy@example.com", "password": password,
        })
        self.assertEqual(reg.status_code, 200, reg.text)
        login = await self.one.post("/api/auth/login", data={
            "username": "legacy", "password": password,
        })
        self.assertEqual(login.status_code, 200, login.text)
        payload = jwt.decode(login.json()["access_token"], settings.SECRET_KEY, algorithms=["HS256"])
        payload.pop("jti")
        legacy_token = jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")
        self.one.cookies.clear()
        self.one.cookies.set(settings.AUTH_COOKIE_NAME, legacy_token, domain="test.local", path="/")
        self.assertEqual((await self.one.get("/api/auth/me")).status_code, 200)

        out = await self.one.post("/api/auth/logout")
        self.assertEqual(out.status_code, 200, out.text)
        self.assertEqual(out.json(), {"ok": True})
        self.assertIn(f"{settings.AUTH_COOKIE_NAME}=", out.headers["set-cookie"])
        self.assertIn("max-age=0", out.headers["set-cookie"].lower())
        self.assertNotIn(settings.AUTH_COOKIE_NAME, self.one.cookies)
        self.assertEqual((await self.one.get("/api/auth/me")).status_code, 401)

    async def test_logout_current_device_preserves_other_device_until_logout_all(self):
        password = token_urlsafe(24)  # Synthetic ephemeral test credential; not stored in the repo.
        reg = await self.one.post("/api/auth/register", json={
            "username": "test", "email": "test@example.com", "password": password,
        })
        self.assertEqual(reg.status_code, 200, reg.text)
        creds = {"username": "test", "password": password}
        first = await self.one.post("/api/auth/login", data=creds)
        second = await self.two.post("/api/auth/login", data=creds)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        token_a = first.json()["access_token"]
        token_b = second.json()["access_token"]
        self.assertNotEqual(token_a, token_b)
        out = await self.one.post("/api/auth/logout")
        self.assertEqual(out.status_code, 200, out.text)
        self.assertEqual((await self.one.get("/api/auth/me", headers={
            "Authorization": "Bearer " + token_a,
        })).status_code, 401)
        self.assertEqual((await self.two.get("/api/auth/me")).status_code, 200)
        all_out = await self.two.post("/api/auth/logout-all")
        self.assertEqual(all_out.status_code, 200, all_out.text)
        self.assertEqual((await self.two.get("/api/auth/me", headers={
            "Authorization": "Bearer " + token_b,
        })).status_code, 401)


if __name__ == "__main__":
    unittest.main()
