"""D4 self-service and administrator deletion require credentials and exact consent."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token, hash_password
from app.database import Base, get_db
from app.main import app
from app.models.user import User
from app.services.account_deletion import resume_deletion
from app.services.account_deletion_journal import read_latest


PASS = "Zebra-orange-planet-2026"


class AccountDeletionHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous_data = os.environ.get("MNEMOX_DATA_DIR")
        os.environ["MNEMOX_DATA_DIR"] = str(Path(self.tmp.name) / "data")
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'db.sqlite'}")
        self.engine = engine
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(engine, expire_on_commit=False)
        factory = self.factory

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.mocks = [
            patch("app.services.account_deletion.async_session_maker", factory),
            patch("app.services.account_deletion.account_deletion_runner.submit"),
            patch("app.services.account_deletion.clear_user_projections"),
            patch("app.services.account_deletion.verify_user_projections_empty"),
        ]
        for part in self.mocks:
            part.start()
        async with factory.begin() as db:
            user_a = User(username="DeleteA", email="deletea@example.com",
                          hashed_password=hash_password(PASS))
            user_b = User(username="KeepB", email="keepb@example.com",
                          hashed_password=hash_password(PASS))
            db.add_all([user_a, user_b])
            await db.flush()
            self.a, self.b = int(user_a.id), int(user_b.id)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        for part in reversed(self.mocks):
            part.stop()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        if self.previous_data is None:
            os.environ.pop("MNEMOX_DATA_DIR", None)
        else:
            os.environ["MNEMOX_DATA_DIR"] = self.previous_data
        self.tmp.cleanup()

    def bearer(self, user_id):
        return {"Authorization": "Bearer " + create_access_token({
            "sub": str(user_id), "token_version": 0,
        })}

    async def test_self_delete_requires_correct_password_exact_username_and_disables(self):
        wrong_case = await self.client.post("/api/account/delete", json={
            "password": PASS, "confirm_username": "deletea",
        }, headers=self.bearer(self.a))
        self.assertEqual(wrong_case.status_code, 400, wrong_case.text)
        bad_password = await self.client.post("/api/account/delete", json={
            "password": "not-the-password", "confirm_username": "DeleteA",
        }, headers=self.bearer(self.a))
        self.assertEqual(bad_password.status_code, 400, bad_password.text)
        async with self.factory() as db:
            self.assertEqual((await db.get(User, self.a)).failed_login_count, 1)
        result = await self.client.post("/api/account/delete", json={
            "password": PASS, "confirm_username": "DeleteA",
        }, headers=self.bearer(self.a))
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.json()["status"], "cleanup_pending")
        self.assertIn("set-cookie", result.headers)
        self.assertIn(result.json()["deletion_id"], read_latest())
        self.assertEqual((await self.client.get("/api/auth/me", headers=self.bearer(self.a))).status_code, 401)
        async with self.factory() as db:
            self.assertFalse((await db.get(User, self.a)).is_active)
            self.assertTrue((await db.get(User, self.b)).is_active)
        completed = await resume_deletion(result.json()["deletion_id"], factory=self.factory)
        self.assertEqual(completed["status"], "completed")

    async def test_pending_deletion_cannot_be_reactivated_by_admin(self):
        async with self.factory.begin() as db:
            admin = await db.get(User, self.b)
            admin.is_admin = True
        requested = await self.client.post("/api/account/delete", json={
            "password": PASS, "confirm_username": "DeleteA",
        }, headers=self.bearer(self.a))
        self.assertEqual(requested.status_code, 202, requested.text)
        reactivated = await self.client.patch(f"/api/admin/users/{self.a}", json={
            "is_active": True,
        }, headers=self.bearer(self.b))
        self.assertEqual(reactivated.status_code, 409, reactivated.text)
        self.assertIn("注销清理中", reactivated.text)
        async with self.factory() as db:
            self.assertFalse((await db.get(User, self.a)).is_active)

    async def test_only_active_admin_cannot_delete_self_with_other_users(self):
        async with self.factory.begin() as db:
            a = await db.get(User, self.a)
            a.is_admin = True
        response = await self.client.post("/api/account/delete", json={
            "password": PASS, "confirm_username": "DeleteA",
        }, headers=self.bearer(self.a))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertFalse(read_latest())
        async with self.factory() as db:
            self.assertTrue((await db.get(User, self.a)).is_active)

    async def test_admin_delete_target_needs_own_password_cannot_target_self(self):
        async with self.factory.begin() as db:
            a = await db.get(User, self.a)
            a.is_admin = True
        no_admin = await self.client.request("DELETE", f"/api/admin/users/{self.a}",
                                             json={"password": PASS}, headers=self.bearer(self.b))
        self.assertEqual(no_admin.status_code, 403, no_admin.text)
        self_admin = await self.client.request("DELETE", f"/api/admin/users/{self.a}",
                                              json={"password": PASS}, headers=self.bearer(self.a))
        self.assertEqual(self_admin.status_code, 400, self_admin.text)
        wrong = await self.client.request("DELETE", f"/api/admin/users/{self.b}",
                                          json={"password": "wrong"}, headers=self.bearer(self.a))
        self.assertEqual(wrong.status_code, 400, wrong.text)
        accepted = await self.client.request("DELETE", f"/api/admin/users/{self.b}",
                                             json={"password": PASS}, headers=self.bearer(self.a))
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["status"], "cleanup_pending")
        async with self.factory() as db:
            self.assertFalse((await db.get(User, self.b)).is_active)
            self.assertTrue((await db.get(User, self.a)).is_active)
        done = await resume_deletion(accepted.json()["deletion_id"], factory=self.factory)
        self.assertEqual(done["status"], "completed", done)
