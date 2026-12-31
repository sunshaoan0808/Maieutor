"""The bell: /api/notifications plus the producers that fill it (coach nudges, progress reminders, new versions).

Goes through the real FastAPI app over an in-memory ASGI transport; only the database is swapped for a temp SQLite file.
"""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app
from app.models.notification import UserNotification
from app.routers import system as system_router
from app.services.coach_action_service import create_coach_nudge
from app.services.coach_skills.base import CoachSkillResult
from app.services.notification_service import record_notification
from app.utils.utc import utc_now_db

URL = "/api/notifications"


class NotificationCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmpdir.name) / 'bell.sqlite3'}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        sessions = self.sessions

        async def _override_get_db():
            async with sessions() as session:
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
        credentials = {"username": name, "password": "Bell-Pass-12345"}
        register = await self.client.post("/api/auth/register", json={**credentials, "email": f"{name}@example.com"})
        self.assertEqual(register.status_code, 200, register.text)
        login = await self.client.post("/api/auth/login", data=credentials)
        self.client.cookies.clear()  # each user speaks only through its own bearer token
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        return headers, register.json()["id"]

    async def record(self, user_id, key, **fields):
        async with self.sessions.begin() as db:
            return await record_notification(db, user_id, kind=fields.pop("kind", "progress"),
                                             title=fields.pop("title", key), dedupe_key=key, **fields)

    async def rows(self, *conditions):
        async with self.sessions() as db:
            return list((await db.scalars(select(UserNotification).where(*conditions).order_by(UserNotification.id))).all())


class BellApiTests(NotificationCase):
    async def test_list_newest_first_with_unread_count_and_read_marks(self):
        headers, uid = await self.login("bell_a")
        empty = (await self.client.get(URL, headers=headers)).json()
        self.assertEqual(empty, {"items": [], "has_more": False, "unread_count": 0})

        await self.record(uid, "first", title="第一条", body="正文", route="/memory", action_label="去确认")
        await self.record(uid, "second", title="第二条", kind="coach", priority="high")
        listing = (await self.client.get(URL, headers=headers)).json()
        self.assertEqual([i["title"] for i in listing["items"]], ["第二条", "第一条"])
        self.assertEqual(listing["unread_count"], 2)
        first = listing["items"][1]
        self.assertEqual({k: first[k] for k in ("kind", "priority", "body", "route", "action_label", "read", "source_type")},
                         {"kind": "progress", "priority": "normal", "body": "正文", "route": "/memory",
                          "action_label": "去确认", "read": False, "source_type": None})
        self.assertEqual(listing["items"][0]["priority"], "high")
        self.assertTrue(first["created_at"].endswith("Z"))

        marked = await self.client.post(f"{URL}/{first['id']}/read", headers=headers)
        self.assertEqual(marked.json(), {"ok": True, "unread_count": 1})
        self.assertEqual((await self.client.get(f"{URL}/unread-count", headers=headers)).json(), {"unread_count": 1})
        unread = (await self.client.get(URL, headers=headers, params={"unread_only": "true"})).json()
        self.assertEqual([i["title"] for i in unread["items"]], ["第二条"])

        everything = await self.client.post(f"{URL}/read-all", headers=headers)
        self.assertEqual(everything.json(), {"ok": True, "marked": 1, "unread_count": 0})
        self.assertTrue(all(i["read"] for i in (await self.client.get(URL, headers=headers)).json()["items"]))

    async def test_users_never_see_or_touch_each_others_notifications(self):
        alice, alice_id = await self.login("bell_alice")
        bob, bob_id = await self.login("bell_bob")
        await self.record(alice_id, "secret", title="Alice 的提醒")
        (row,) = await self.rows(UserNotification.user_id == alice_id)

        self.assertEqual((await self.client.get(URL, headers=bob)).json()["items"], [])
        self.assertEqual((await self.client.post(f"{URL}/{row.id}/read", headers=bob)).status_code, 404)
        await self.client.post(f"{URL}/read-all", headers=bob)
        self.assertIsNone((await self.rows(UserNotification.id == row.id))[0].read_at)
        self.assertEqual((await self.client.get(URL)).status_code, 401)

    async def test_pages_with_limit_and_offset(self):
        headers, uid = await self.login("bell_pages")
        for n in range(5):
            await self.record(uid, f"n{n}", title=f"第 {n} 条")
        page = (await self.client.get(URL, headers=headers, params={"limit": 2, "offset": 2})).json()
        self.assertEqual(len(page["items"]), 2)
        self.assertTrue(page["has_more"])
        last = (await self.client.get(URL, headers=headers, params={"limit": 2, "offset": 4})).json()
        self.assertEqual((len(last["items"]), last["has_more"]), (1, False))
        self.assertEqual((await self.client.get(URL, headers=headers, params={"limit": 51})).status_code, 422)


class RecordNotificationTests(NotificationCase):
    async def test_a_dedupe_key_is_stored_once_and_refresh_updates_and_reopens_it(self):
        _, uid = await self.login("bell_dedupe")
        self.assertTrue(await self.record(uid, "same", title="原来的"))
        self.assertFalse(await self.record(uid, "same", title="重复的"))
        (row,) = await self.rows(UserNotification.user_id == uid)
        self.assertEqual(row.title, "原来的")

        async with self.sessions.begin() as db:
            (await db.get(UserNotification, row.id)).read_at = utc_now_db()
        self.assertTrue(await self.record(uid, "same", title="更新后的", body="新的进展", refresh=True))
        (row,) = await self.rows(UserNotification.user_id == uid)
        self.assertEqual((row.title, row.body, row.read_at), ("更新后的", "新的进展", None))

    async def test_only_in_app_routes_are_kept_and_text_is_clipped(self):
        _, uid = await self.login("bell_routes")
        for key, route in (("a", "https://evil.example/x"), ("b", "//evil.example"), ("c", "/\\evil"),
                           ("d", "javascript:alert(1)"), ("e", "/conversations/7")):
            await self.record(uid, key, route=route, title="t" * 300)
        rows = await self.rows(UserNotification.user_id == uid)
        self.assertEqual([r.route for r in rows], [None, None, None, None, "/conversations/7"])
        self.assertEqual({len(r.title) for r in rows}, {200})

    async def test_unknown_kinds_are_refused(self):
        _, uid = await self.login("bell_kind")
        with self.assertRaises(ValueError):
            await self.record(uid, "x", kind="marketing")

    async def test_only_the_last_30_days_are_listed_and_older_rows_are_purged(self):
        headers, uid = await self.login("bell_old")
        await self.record(uid, "old", title="旧的")
        async with self.sessions.begin() as db:
            (old,) = (await db.scalars(select(UserNotification))).all()
            old.created_at = utc_now_db() - timedelta(days=31)
        listing = (await self.client.get(URL, headers=headers)).json()
        self.assertEqual((listing["items"], listing["unread_count"]), ([], 0))

        await self.record(uid, "new", title="新的")
        self.assertEqual([r.dedupe_key for r in await self.rows(UserNotification.user_id == uid)], ["new"])


class ProducerTests(NotificationCase):
    async def test_a_coach_nudge_lands_in_the_bell_and_answering_it_marks_it_read(self):
        headers, uid = await self.login("bell_coach")
        async with self.sessions.begin() as db:
            nudge = await create_coach_nudge(
                db, uid, event_id=None, skill_id="focus_restart", policy={"priority": "high"},
                result=CoachSkillResult(title="先做 10 分钟", body="从最小的一步开始。",
                                        suggested_action={"label": "开始专注", "route": "/pomodoro"}),
            )
        (row,) = await self.rows(UserNotification.user_id == uid)
        self.assertEqual((row.kind, row.priority, row.title, row.route, row.action_label, row.source_id),
                         ("coach", "high", "先做 10 分钟", "/pomodoro", "开始专注", nudge["id"]))
        (listed,) = (await self.client.get(URL, headers=headers)).json()["items"]
        self.assertEqual((listed["source_type"], listed["source_id"]), ("coach_nudge", nudge["id"]))

        answered = await self.client.post(f"/api/coach/nudges/{nudge['id']}/feedback", headers=headers,
                                          json={"outcome": "later"})
        self.assertEqual(answered.status_code, 200, answered.text)
        self.assertIsNotNone((await self.rows(UserNotification.id == row.id))[0].read_at)

    async def test_todays_progress_reminder_is_recorded_once_per_day_and_risk(self):
        headers, uid = await self.login("bell_progress")
        # This test covers idempotent bell delivery for users with valid activity;
        # the fresh-user gate has its own regression below.
        with patch("app.routers.interventions._should_notify_progress", return_value=True):
            for _ in range(3):
                report = (await self.client.get("/api/interventions/daily", headers=headers)).json()
            self.assertTrue(report["should_push"])
            (row,) = await self.rows(UserNotification.user_id == uid)
            self.assertEqual((row.kind, row.title, row.route, row.dedupe_key),
                             ("progress", report["push_title"], "/eda?tab=intervention",
                              f"progress:{report['date']}:{report['risk_level']}"))

            await self.client.get("/api/interventions/daily", headers=headers, params={"days_offset": -1})
            self.assertEqual(len(await self.rows(UserNotification.user_id == uid)), 1)

    async def test_new_account_without_study_records_has_no_progress_notification(self):
        headers, uid = await self.login("bell_new")
        for _ in range(3):
            report = (await self.client.get("/api/interventions/daily", headers=headers)).json()
            self.assertFalse(report["should_push"])
        self.assertEqual(await self.rows(UserNotification.user_id == uid), [])

    async def test_private_maieutor_update_manifest_404_is_silent(self):
        headers, uid = await self.login("bell_private_manifest")
        transport = httpx.MockTransport(
            lambda request: httpx.Response(404, json={"message": "Not Found"}))
        fake_httpx = SimpleNamespace(
            AsyncClient=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
            HTTPError=httpx.HTTPError,
            HTTPStatusError=httpx.HTTPStatusError,
        )
        with patch.object(system_router, "httpx", fake_httpx), \
                patch.object(system_router.settings, "APP_UPDATE_MANIFEST_URL",
                             "https://raw.githubusercontent.com/wlohf/Maieutor/main/release-manifest/latest.json"):
            response = await self.client.get("/api/system/update-check", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertFalse(payload["has_update"])
        self.assertIsNone(payload["latest_version"])
        self.assertEqual(await self.rows(UserNotification.user_id == uid), [])

    async def test_a_new_version_is_announced_once(self):
        headers, uid = await self.login("bell_update")
        manifest = {"latest_version": "99.0.0", "release_notes": "新功能"}
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=manifest))
        fake_httpx = SimpleNamespace(
            AsyncClient=lambda **kw: httpx.AsyncClient(transport=transport, **kw), HTTPError=httpx.HTTPError,
        )
        with patch.object(system_router, "httpx", fake_httpx), \
                patch.object(system_router.settings, "APP_UPDATE_MANIFEST_URL", "https://updates.example/manifest.json"):
            for _ in range(2):
                checked = await self.client.get("/api/system/update-check", headers=headers)
                self.assertTrue(checked.json()["has_update"], checked.text)
            manifest["latest_version"] = system_router.settings.APP_VERSION
            await self.client.get("/api/system/update-check", headers=headers)
        (row,) = await self.rows(UserNotification.user_id == uid)
        self.assertEqual((row.kind, row.title, row.dedupe_key), ("app_update", "启问 v99.0.0 已发布", "app_update:99.0.0"))

    async def test_update_check_strips_non_https_urls(self):
        headers, _uid = await self.login("bell_update_url_filter")
        manifest = {
            "latest_version": "99.1.0",
            "release_notes": "安全校验",
            "release_page": "javascript:alert(1)",
            "download_url": "http://insecure.example/app.exe",
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=manifest))
        fake_httpx = SimpleNamespace(
            AsyncClient=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
            HTTPError=httpx.HTTPError,
            HTTPStatusError=httpx.HTTPStatusError,
        )
        with patch.object(system_router, "httpx", fake_httpx), \
                patch.object(system_router.settings, "APP_UPDATE_MANIFEST_URL", "https://updates.example/manifest.json"):
            checked = await self.client.get("/api/system/update-check", headers=headers)
        self.assertEqual(checked.status_code, 200, checked.text)
        body = checked.json()
        self.assertTrue(body["has_update"])
        self.assertIsNone(body["release_page"])
        self.assertIsNone(body["download_url"])
