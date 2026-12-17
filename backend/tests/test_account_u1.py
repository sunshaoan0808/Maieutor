"""U1 account administration, invites and password-reset behavior."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app
from app.models.account import AccountToken, InviteCode
from app.models.user import User
from app.services.account_service import token_digest


class AccountU1Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'account.db'}",
            connect_args={"timeout": 20},
        )
        async with self.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        sessions = self.sessions

        async def override():
            async with sessions() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmp.cleanup()

    async def register(self, name, *, invite=None, email=None):
        body = {"username": name, "email": email or f"{name}@example.com", "password": "Zebra-orange-planet-2026"}
        if invite is not None:
            body["invite_code"] = invite
        return await self.client.post("/api/auth/register", json=body)

    async def login(self, identifier, password):
        return await self.client.post("/api/auth/login", data={"username": identifier, "password": password})

    async def first_admin(self):
        res = await self.register("AdminOne")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(res.json()["is_admin"])
        login = await self.login("adminone", "Zebra-orange-planet-2026")
        self.assertEqual(login.status_code, 200, login.text)
        return login.json()["access_token"]

    def bearer(self, token):
        return {"Authorization": f"Bearer {token}"}

    async def test_opt_in_registration_session_is_for_new_user_only(self):
        await self.register('AdminOne')
        self.assertEqual((await self.client.get('/api/auth/me')).status_code, 401)
        body = dict(username='NewStudent', email='new@example.com', password='Zebra-orange-planet-2026', sign_in=True)
        result = await self.client.post('/api/auth/register', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn('httponly', result.headers['set-cookie'].lower())
        self.assertNotIn('access_token', result.json())
        self.assertEqual((await self.client.get('/api/auth/me')).json()['id'], result.json()['id'])
        self.client.cookies.clear()
        self.assertEqual((await self.client.post('/api/auth/register', json=body)).status_code, 400)
        self.assertEqual((await self.client.get('/api/auth/me')).status_code, 401)

    async def test_registration_casefold_first_admin_and_mode(self):
        public = await self.client.get("/api/system/public-config")
        self.assertEqual(public.status_code, 200, public.text)
        self.assertTrue(public.json()["first_user"])
        adm = await self.first_admin()
        public = await self.client.get("/api/system/public-config")
        self.assertFalse(public.json()["first_user"])
        email_login = await self.login("ADMINONE@EXAMPLE.COM", "Zebra-orange-planet-2026")
        self.assertEqual(email_login.status_code, 200, email_login.text)
        duplicate = await self.register("ADMINONE", email="other@example.com")
        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        closed = await self.client.put("/api/admin/settings",
                                       json={"registration_mode": "closed"}, headers=self.bearer(adm))
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual((await self.client.get("/api/system/public-config")).json()["registration_mode"], "closed")
        self.assertEqual((await self.register("newuser")).status_code, 403)
        unknown = await self.client.get("/api/admin/users", headers={"Authorization": "Bearer invalid-token"})
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual((await self.client.get("/api/admin/users", headers=self.bearer(adm))).status_code, 200)

    async def test_invite_last_use_admin_and_reset_link(self):
        adm = await self.first_admin()
        await self.client.put("/api/admin/settings", json={"registration_mode": "invite"}, headers=self.bearer(adm))
        invited = await self.client.post("/api/admin/invites", json={"note": "trial"}, headers=self.bearer(adm))
        self.assertEqual(invited.status_code, 200, invited.text)
        code = invited.json()["code"]
        async with self.sessions() as db:
            stored = (await db.scalars(select(InviteCode))).all()
            self.assertEqual(len(stored), 1)
            self.assertNotEqual(stored[0].code_hash, code)
        first = await self.register("learner1", invite=code.lower())
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()["is_admin"])
        self.assertEqual((await self.register("learner2", invite=code)).status_code, 400)
        users = await self.client.get("/api/admin/users", headers=self.bearer(adm))
        self.assertEqual(users.json()["total"], 2)
        user_id = first.json()["id"]
        reset = await self.client.post(f"/api/admin/users/{user_id}/reset-link", headers=self.bearer(adm))
        self.assertEqual(reset.status_code, 200, reset.text)
        token = reset.json()["token"]
        async with self.sessions() as db:
            stored = (await db.scalars(select(AccountToken))).all()
            self.assertEqual(stored[-1].token_hash, token_digest(token))
            self.assertNotEqual(stored[-1].token_hash, token)
        check = await self.client.get("/api/auth/password-reset/check", params={"token": token})
        self.assertEqual(check.json()["username"], "learner1")
        old_login = await self.login("learner1", "Zebra-orange-planet-2026")
        old_token = old_login.json()["access_token"]
        confirm = await self.client.post("/api/auth/password-reset/confirm",
                                         json={"token": token, "new_password": "Brand-new-safe-password-2026"})
        self.assertEqual(confirm.status_code, 200, confirm.text)
        self.assertFalse((await self.client.get("/api/auth/password-reset/check", params={"token": token})).json()["valid"])
        self.assertEqual((await self.client.post("/api/auth/password-reset/confirm",
                          json={"token": token, "new_password": "Brand-newer-pass-2026"})).status_code, 400)
        self.assertEqual((await self.client.get("/api/auth/me", headers=self.bearer(old_token))).status_code, 401)
        self.assertEqual((await self.login("LEARNER1", "Brand-new-safe-password-2026")).status_code, 200)
        learner = await self.login("learner1", "Brand-new-safe-password-2026")
        self.assertEqual((await self.client.get("/api/admin/users",
                          headers=self.bearer(learner.json()["access_token"]))).status_code, 403)
        no_self = await self.client.patch(f"/api/admin/users/{1}", json={"is_admin": False}, headers=self.bearer(adm))
        self.assertEqual(no_self.status_code, 400, no_self.text)

    async def test_disabled_user_cannot_sign_in_or_use_previous_token(self):
        adm = await self.first_admin()
        person = await self.register("disabled_person")
        self.assertEqual(person.status_code, 200, person.text)
        prior = await self.login("disabled_person", "Zebra-orange-planet-2026")
        self.assertEqual(prior.status_code, 200, prior.text)
        disabled = await self.client.patch(f"/api/admin/users/{person.json()['id']}",
            json={"is_active": False}, headers=self.bearer(adm))
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()["is_active"])
        fresh_login = await self.login("disabled_person", "Zebra-orange-planet-2026")
        self.assertEqual(fresh_login.status_code, 401, fresh_login.text)
        old_access = await self.client.get("/api/auth/me", headers=self.bearer(prior.json()["access_token"]))
        self.assertEqual(old_access.status_code, 401, old_access.text)

    async def test_change_password_keeps_current_device_only(self):
        adm = await self.first_admin()
        changed = await self.client.post("/api/auth/password",
                                         json={"current_password": "Zebra-orange-planet-2026",
                                               "new_password": "New-secure-admin-pass-2026"}, headers=self.bearer(adm))
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertIn("set-cookie", changed.headers)
        self.assertEqual((await self.client.get("/api/auth/me", headers=self.bearer(adm))).status_code, 401)
        self.assertEqual((await self.client.get("/api/auth/me")).status_code, 200)
        self.assertEqual((await self.login("adminone", "Zebra-orange-planet-2026")).status_code, 401)
        self.assertEqual((await self.login("adminone", "New-secure-admin-pass-2026")).status_code, 200)

    async def test_admin_user_creation_requires_reset_password(self):
        adm = await self.first_admin()
        response = await self.client.post("/api/admin/users",
                                           json={"username": "NewMember", "email": "newmember@example.com"},
                                           headers=self.bearer(adm))
        self.assertEqual(response.status_code, 200, response.text)
        token = response.json()["token"]
        self.assertFalse(response.json()["user"]["is_admin"])
        changed = await self.client.post("/api/auth/password-reset/confirm",
                                         json={"token": token, "new_password": "Silver-lantern-forest-2026"})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((await self.login("NEWmember", "Silver-lantern-forest-2026")).status_code, 200)

    async def test_email_change_requires_current_password_and_remains_unique(self):
        adm = await self.first_admin()
        first = await self.register("student_1")
        self.assertEqual(first.status_code, 200, first.text)
        unauth = await self.client.post("/api/auth/email/change", json={
            "current_password": "wrong", "new_email": "newadmin@example.org",
        }, headers=self.bearer(adm))
        self.assertEqual(unauth.status_code, 400, unauth.text)
        changed = await self.client.post("/api/auth/email/change", json={
            "current_password": "Zebra-orange-planet-2026",
            "new_email": "NewAdmin@Example.ORG",
        }, headers=self.bearer(adm))
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["status"], "changed")
        self.assertEqual(changed.json()["user"]["email"], "newadmin@example.org")
        old_address = await self.login("AdminOne@example.com", "Zebra-orange-planet-2026")
        self.assertEqual(old_address.status_code, 401)
        new_address = await self.login("NEWADMIN@EXAMPLE.ORG", "Zebra-orange-planet-2026")
        self.assertEqual(new_address.status_code, 200, new_address.text)
        collision = await self.client.post("/api/auth/email/change", json={
            "current_password": "Zebra-orange-planet-2026",
            "new_email": "student_1@EXAMPLE.COM",
        }, headers=self.bearer(adm))
        self.assertEqual(collision.status_code, 400, collision.text)
        async with self.sessions() as db:
            admin_user = await db.scalar(select(User).where(User.username_key == "adminone"))
            self.assertEqual(admin_user.email, "newadmin@example.org")

    async def test_concurrent_invite_last_use_is_atomic(self):
        admin_token = await self.first_admin()
        response = await self.client.post("/api/admin/invites", json={"max_uses": 1},
                                          headers=self.bearer(admin_token))
        code = response.json()["code"]
        await self.client.put("/api/admin/settings", json={"registration_mode": "invite"},
                              headers=self.bearer(admin_token))
        first, second = await asyncio.gather(
            self.register("invite_a", invite=code),
            self.register("invite_b", invite=code),
        )
        self.assertEqual(sorted([first.status_code, second.status_code]), [200, 400], [first.text, second.text])
        async with self.sessions() as db:
            invite = (await db.scalars(select(InviteCode))).one()
            self.assertEqual(invite.used_count, 1)

    async def test_cli_admin_and_registration_and_reset_link(self):
        from argparse import Namespace
        from unittest.mock import patch
        from app.cli import accounts
        await self.first_admin()
        member = await self.register("cli_member")
        self.assertEqual(member.status_code, 200, member.text)
        with patch.object(accounts, "async_session_maker", self.sessions):
            initial = await accounts.run(Namespace(command="list"))
            self.assertIn("cli_member", initial)
            self.assertNotIn("Zebra-orange-planet-2026", initial)
            promoted = await accounts.run(Namespace(command="promote", username="CLI_MEMBER"))
            self.assertIn("admin=True", promoted)
            demoted = await accounts.run(Namespace(command="demote", username="AdminOne"))
            self.assertIn("admin=False", demoted)
            with self.assertRaisesRegex(ValueError, "last active administrator"):
                await accounts.run(Namespace(command="demote", username="cli_member"))
            mode = await accounts.run(Namespace(command="set-registration", mode="invite"))
            self.assertIn("invite", mode)
            self.assertEqual((await self.client.get("/api/system/public-config")).json()["registration_mode"], "invite")
            link = await accounts.run(Namespace(command="reset-link", username="cli_member"))
            self.assertIn("/reset-password?token=", link)
            token = link.split("?token=")[1].strip()
            self.assertTrue((await self.client.get("/api/auth/password-reset/check", params={"token": token})).json()["valid"])
            password_result = await accounts.run(Namespace(command="set-password", username="cli_member"),
                                                 password="New-lantern-forest-pass-2026")
            self.assertIn("old sessions revoked", password_result)
            self.assertFalse((await self.client.get("/api/auth/password-reset/check", params={"token": token})).json()["valid"])
            self.assertEqual((await self.login("cli_member", "New-lantern-forest-pass-2026")).status_code, 200)

    async def test_concurrent_first_registration_only_one_admin(self):
        one, two = await asyncio.gather(self.register("firstONE"), self.register("firstTWO"))
        results = [one, two]
        self.assertTrue(all(r.status_code == 200 for r in results), [r.text for r in results])
        self.assertEqual(sum(bool(r.json()["is_admin"]) for r in results), 1)


if __name__ == "__main__":
    unittest.main()
