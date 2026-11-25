"""Optional SMTP mail authentication: reset privacy, ownership and verification."""
from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models.account import AccountToken
from app.models.user import User

PASSWORD = "Zebra-orange-planet-2026"


def find_token(body: str, kind: str) -> str:
    match = re.search(rf"https://maieutor.example.test/{kind}\?token=([A-Za-z0-9_\-]+)", body)
    if not match:
        raise AssertionError(f"no {kind} link in fake email")
    return match.group(1)


class EmailAccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'email.db'}",
                                          connect_args={"timeout": 25})
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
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
        self.patches = [
            patch.object(settings, "SMTP_HOST", "127.0.0.1"),
            patch.object(settings, "SMTP_FROM", "Maieutor <no-reply@example.com>"),
            patch.object(settings, "SMTP_SECURITY", "none"),
            patch.object(settings, "PUBLIC_BASE_URL", "https://maieutor.example.test"),
            patch.object(settings, "EMAIL_RESET_TOKEN_MINUTES", 30),
        ]
        for part in self.patches: part.start()
        self.safe_send = patch("app.routers.auth.safe_send_mail", new_callable=AsyncMock)
        self.send = patch("app.routers.auth.send_mail", new_callable=AsyncMock)
        self.admin_send = patch("app.services.mailer.send_mail", new_callable=AsyncMock)
        self.safe_mock = self.safe_send.start()
        self.send_mock = self.send.start()
        self.admin_send_mock = self.admin_send.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                       base_url="http://maieutor.example.test")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmp.cleanup()
        self.safe_send.stop()
        self.send.stop()
        self.admin_send.stop()
        for part in reversed(self.patches): part.stop()

    async def register(self, username: str, email: str | None = None):
        return await self.client.post("/api/auth/register", json={
            "username": username, "email": email or f"{username}@example.com",
            "password": PASSWORD,
        })

    async def login(self, user: str, password: str = PASSWORD):
        return await self.client.post("/api/auth/login", data={"username": user, "password": password})

    async def first_admin(self):
        response = await self.register("EmailAdmin")
        self.assertEqual(response.status_code, 200, response.text)
        response = await self.login("EmailAdmin")
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    async def test_public_email_flag_and_unknown_user_privacy_and_rate_limit(self):
        info = await self.client.get("/api/system/public-config")
        self.assertTrue(info.json()["email_enabled"])
        self.assertEqual(info.json()["email_reset_minutes"], 30)
        await self.first_admin()
        self.safe_mock.reset_mock()
        unknown = await self.client.post("/api/auth/password-reset/request", json={"login": "nobody"})
        self.assertEqual(unknown.status_code, 200, unknown.text)
        self.safe_mock.assert_not_called()
        for n in range(4):
            known = await self.client.post(
                "/api/auth/password-reset/request",
                json={"login": "EMAILADMIN@EXAMPLE.COM"},
                headers={"Host": "evil.example"},
            )
            self.assertEqual(known.status_code, 200, (n, known.text))
        self.assertEqual(self.safe_mock.await_count, 3)
        recipient, subject, text, html = self.safe_mock.await_args.args
        self.assertEqual(recipient, "emailadmin@example.com")
        self.assertIn("maieutor.example.test/reset-password?token=", text)
        self.assertNotIn("evil.example", text)
        self.assertIn("30", text)
        self.assertIn("reset", text.lower() if "reset" in text.lower() else subject.lower())
        async with self.sessions() as db:
            tokens = (await db.scalars(select(AccountToken).where(AccountToken.purpose == "password_reset"))).all()
            self.assertEqual(len(tokens), 3)
            self.assertEqual(len({t.token_hash for t in tokens}), 3)
            self.assertEqual(sum(t.used_at is None for t in tokens), 1)

    async def test_reset_email_link_is_one_time_and_expires_current_sessions(self):
        await self.first_admin()
        old = (await self.login("EmailAdmin")).json()["access_token"]
        self.safe_mock.reset_mock()
        response = await self.client.post("/api/auth/password-reset/request", json={"login": "emailadmin"})
        self.assertEqual(response.status_code, 200, response.text)
        token = find_token(self.safe_mock.await_args.args[2], "reset-password")
        confirm = await self.client.post("/api/auth/password-reset/confirm", json={
            "token": token, "new_password": "Strong-silver-orbit-2026",
        })
        self.assertEqual(confirm.status_code, 200, confirm.text)
        again = await self.client.post("/api/auth/password-reset/confirm", json={
            "token": token, "new_password": "Strong-stone-mountain-2026",
        })
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual((await self.client.get("/api/auth/me",
                         headers={"Authorization": "Bearer " + old})).status_code, 401)
        self.assertEqual((await self.login("EmailAdmin", "Strong-silver-orbit-2026")).status_code, 200)

    async def test_signup_verification_and_reused_link_rejected(self):
        response = await self.register("VerifyMe")
        self.assertEqual(response.status_code, 200, response.text)
        verify_calls = [args for args in self.safe_mock.await_args_list if args.args[0] == "verifyme@example.com"]
        self.assertEqual(len(verify_calls), 1)
        token = find_token(verify_calls[0].args[2], "verify-email")
        auth = await self.login("VerifyMe")
        bearer = {"Authorization": "Bearer " + auth.json()["access_token"]}
        self.assertFalse((await self.client.get("/api/auth/me", headers=bearer)).json()["email_verified"])
        verify = await self.client.post("/api/auth/email/verify/confirm", json={"token": token})
        self.assertEqual(verify.status_code, 200, verify.text)
        self.assertEqual(verify.json()["status"], "verified")
        self.assertTrue((await self.client.get("/api/auth/me", headers=bearer)).json()["email_verified"])
        self.assertEqual((await self.client.post("/api/auth/email/verify/confirm",
                                                json={"token": token})).status_code, 400)
        self.assertEqual((await self.client.post("/api/auth/email/verify/send",
                                                headers=bearer)).status_code, 400)

    async def test_change_email_pending_verify_and_cancel(self):
        await self.first_admin()
        auth = await self.login("EmailAdmin")
        bearer = {"Authorization": "Bearer " + auth.json()["access_token"]}
        before = await self.client.get("/api/auth/me", headers=bearer)
        self.assertEqual(before.json()["email"], "emailadmin@example.com")
        response = await self.client.post("/api/auth/email/change", json={
            "current_password": PASSWORD, "new_email": "NewBox@example.com",
        }, headers=bearer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "pending")
        self.assertEqual(response.json()["user"]["email"], "emailadmin@example.com")
        self.assertEqual(response.json()["user"]["pending_email"], "newbox@example.com")
        self.send_mock.assert_awaited_once()
        self.assertEqual(self.send_mock.await_args.args[0], "newbox@example.com")
        token = find_token(self.send_mock.await_args.args[2], "verify-email")
        verified = await self.client.post("/api/auth/email/verify/confirm", json={"token": token})
        self.assertEqual(verified.status_code, 200, verified.text)
        self.assertEqual(verified.json()["status"], "changed")
        after = await self.client.get("/api/auth/me", headers=bearer)
        self.assertEqual(after.json()["email"], "newbox@example.com")
        self.assertTrue(after.json()["email_verified"])
        self.assertIsNone(after.json()["pending_email"])
        self.assertEqual((await self.login("NewBox@example.com")).status_code, 200)
        self.assertEqual((await self.client.post("/api/auth/email/verify/confirm",
                                                json={"token": token})).status_code, 400)

        self.send_mock.reset_mock()
        requested = await self.client.post("/api/auth/email/change", json={
            "current_password": PASSWORD, "new_email": "NextBox@example.com",
        }, headers=bearer)
        self.assertEqual(requested.status_code, 200, requested.text)
        token2 = find_token(self.send_mock.await_args.args[2], "verify-email")
        cancel = await self.client.delete("/api/auth/email/pending", headers=bearer)
        self.assertEqual(cancel.status_code, 200, cancel.text)
        self.assertEqual((await self.client.post("/api/auth/email/verify/confirm",
                                                json={"token": token2})).status_code, 400)

    async def test_email_collision_at_confirmation_rejected(self):
        await self.first_admin()
        auth = await self.login("EmailAdmin")
        bearer = {"Authorization": "Bearer " + auth.json()["access_token"]}
        response = await self.client.post("/api/auth/email/change", json={
            "current_password": PASSWORD, "new_email": "TakenLater@example.com",
        }, headers=bearer)
        self.assertEqual(response.status_code, 200, response.text)
        token = find_token(self.send_mock.await_args.args[2], "verify-email")
        other = await self.register("OtherHolder", email="takenlater@example.com")
        self.assertEqual(other.status_code, 200, other.text)
        failed = await self.client.post("/api/auth/email/verify/confirm", json={"token": token})
        self.assertEqual(failed.status_code, 400, failed.text)
        self.assertEqual((await self.client.get("/api/auth/me", headers=bearer)).json()["email"],
                         "emailadmin@example.com")

    async def test_verification_resends_capped_and_same_token_is_single_use(self):
        await self.register("NeedVerify")
        login = await self.login("NeedVerify")
        bearer = {"Authorization": "Bearer " + login.json()["access_token"]}
        # Automatic registration verification already uses one of 3 hourly sends.
        for _ in range(2):
            sent = await self.client.post("/api/auth/email/verify/send", headers=bearer)
            self.assertEqual(sent.status_code, 200, sent.text)
        capped = await self.client.post("/api/auth/email/verify/send", headers=bearer)
        self.assertEqual(capped.status_code, 429, capped.text)
        token = find_token(self.send_mock.await_args.args[2], "verify-email")
        first, second = await asyncio.gather(
            self.client.post("/api/auth/email/verify/confirm", json={"token": token}),
            self.client.post("/api/auth/email/verify/confirm", json={"token": token}),
        )
        self.assertEqual(sorted((first.status_code, second.status_code)), [200, 400],
                         (first.text, second.text))

    async def test_mail_disabled_keeps_direct_email_change_and_admin_reset(self):
        with patch.object(settings, "SMTP_HOST", ""):
            info = await self.client.get("/api/system/public-config")
            self.assertFalse(info.json()["email_enabled"])
            result = await self.client.post("/api/auth/password-reset/request", json={"login": "unknown"})
            self.assertEqual(result.status_code, 400, result.text)
            await self.first_admin()
            bearer_login = await self.login("EmailAdmin")
            headers = {"Authorization": "Bearer " + bearer_login.json()["access_token"]}
            response = await self.client.post("/api/auth/email/change", json={
                "current_password": PASSWORD, "new_email": "direct@example.com",
            }, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], "changed")
            self.assertFalse(response.json()["user"]["email_verified"])
            self.assertIsNone(response.json()["user"]["pending_email"])

    async def test_failed_delivery_preserves_pending_change_and_sends_old_mail_alert(self):
        await self.first_admin()
        logged = await self.login("EmailAdmin")
        headers = {"Authorization": "Bearer " + logged.json()["access_token"]}
        self.safe_mock.reset_mock()
        self.send_mock.side_effect = RuntimeError("SMTPConnectError")
        failed = await self.client.post("/api/auth/email/change", json={
            "current_password": PASSWORD, "new_email": "retry@example.com",
        }, headers=headers)
        self.assertEqual(failed.status_code, 503, failed.text)
        self.safe_mock.assert_awaited()
        self.assertEqual(self.safe_mock.await_args.args[0], "emailadmin@example.com")
        info = (await self.client.get("/api/auth/me", headers=headers)).json()
        self.assertEqual(info["email"], "emailadmin@example.com")
        self.assertEqual(info["pending_email"], "retry@example.com")
        self.send_mock.side_effect = None
        resent = await self.client.post("/api/auth/email/verify/send", headers=headers)
        self.assertEqual(resent.status_code, 200, resent.text)
        self.assertEqual(self.send_mock.await_args.args[0], "retry@example.com")

    async def test_password_change_sends_security_alert_when_enabled(self):
        await self.first_admin()
        logged = await self.login("EmailAdmin")
        headers = {"Authorization": "Bearer " + logged.json()["access_token"]}
        self.safe_mock.reset_mock()
        changed = await self.client.post("/api/auth/password", json={
            "current_password": PASSWORD, "new_password": "New-sky-lantern-2026",
        }, headers=headers)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.safe_mock.assert_awaited()
        args = self.safe_mock.await_args.args
        self.assertEqual(args[0], "emailadmin@example.com")
        self.assertIn("密码已修改", args[1])

    async def test_admin_settings_do_not_expose_smtp_credentials(self):
        auth = await self.first_admin()
        with patch.object(settings, "SMTP_PASSWORD", "secret-not-to-expose"), \
             patch.object(settings, "SMTP_USERNAME", "mail-service-user"):
            response = await self.client.get("/api/admin/settings", headers=auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["email_enabled"])
        self.assertTrue(response.json()["public_base_url_set"])
        self.assertEqual(response.json()["smtp_host"], "127.0.0.1")
        self.assertNotIn("secret-not-to-expose", response.text)
        self.assertNotIn("mail-service-user", response.text)

    async def test_smtp_failure_does_not_rollback_registration_and_admin_email_test(self):
        from app.services.mailer import safe_send_mail
        with patch("app.routers.auth.safe_send_mail", safe_send_mail), \
             patch("app.services.mailer._send_mail_blocking", side_effect=OSError("smtp down")):
            account = await self.register("MailerDown")
        self.assertEqual(account.status_code, 200, account.text)
        async with self.sessions() as db:
            user = await db.scalar(select(User).where(User.username_key == "mailerdown"))
            self.assertIsNotNone(user)
        login = await self.login("MailerDown")
        auth = {"Authorization": "Bearer " + login.json()["access_token"]}
        response = await self.client.post("/api/admin/email/test", headers=auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.admin_send_mock.assert_awaited()
        self.assertEqual(self.admin_send_mock.await_args.args[0], "mailerdown@example.com")
        self.admin_send_mock.side_effect = RuntimeError("SMTPConnectError")
        failed = await self.client.post("/api/admin/email/test", headers=auth)
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertNotIn("smtp down", failed.text)


if __name__ == "__main__":
    unittest.main()
